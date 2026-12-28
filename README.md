# <sub><img src="https://raw.githubusercontent.com/marq24/ha-fordpass/main/custom_components/fordpass/brand/icon48.png" style="align:bottom;"></sub> Ford™ (aka FordPass™) for Home Assistant support for EV/PHEV/Petrol/Diesel Ford & Lincoln Vehicles
## Supporting all Ford vehicles with Ford™App (aka FordPass™) & Lincoln vehicles with Lincoln™App (aka The Lincoln Way™) connectivity

<!--
# IMPORTANT 2025/10/22 - Integration Setup does NOT WORK ANYLONGER

I am sorry to let you know that Ford have changed once again the initial login procedure to receive an initial ACCESS-Token for a Ford vehicle. This means that NEW users currently can't set up this integration - since the complete Setup will NOT work.

This was just a question of time when this will happen - but we will see IF and WHEN it's possible again to dig a new tunnel though the Ford backends :-/

If you currently have your integration configured, then you might be lucky and this will continue to work... *sigh* - I'll keep you update.
-->

<!--
> [!NOTE]  
> Highlights information that users should take into account, even when skimming.

> [!TIP]
> Optional information to help a user be more successful.

> [!IMPORTANT]  
> Crucial information necessary for users to succeed.

> [!WARNING]  
> Critical content demanding immediate user attention due to potential risks.

> [!CAUTION]
> Negative potential consequences of an action.
-->

[![hacs_badge][hacsbadge]][hacs] [![hainstall][hainstallbadge]][hainstall] [![github][ghsbadge]][ghs] [![Wero][werobadge]][wero] [![Revolut][revolutbadge]][revolut] [![ApplePay][applepaybadge]][applepay] [![BuyMeCoffee][buymecoffeebadge]][buymecoffee] [![wise][wisebadge]][wise] [![PayPal][paypalbadge]][paypal] 

> [!WARNING]
> ## General Disclaimer
> **This integration is not officially supported by Ford, and as such, using this integration could have unexpected/unwanted results.**
>
> Please be aware that I am developing this integration to the best of my knowledge and belief, but can't give a guarantee. Therefore, use this integration **at your own risk**! [ _I am not affiliated with Ford in any way._]
>
> ## Ford™App & Lincoln™App (FordPass™/The Lincoln Way™) Account Disclaimer 
> **The use of this HA integration _could_ lead to a (temporary) lock of your FordPass™/The Lincoln Way™ account.**
> Since Ford does not officially support this integration, using it could result in you being **locked out** from your FordPass™/The Lincoln Way™ account.
>
> **It's recommended** to use/create a **separate FordPass™/The Lincoln Way™ account** for this integration ([see the 'step-by-step' procedure further below](https://github.com/marq24/ha-fordpass?tab=readme-ov-file#use-of-a-separate-fordpassthe-lincoln-way-account-is-recommended)).
>
> _I haven't heard (since the release of the WebSockt variant) of a user where Ford has temporarily locked the account because of the usage of this integration. **But** this does not mean that this could not happen_.


> [!IMPORTANT]
> ## Rebranding of FordPass™/The Lincoln Way™ in the end of 2025
> ### FordPass™ App is now Ford™App
> Ford has rebranded the _FordPass™ App_ to just **Ford™ App**. The same applies to _The Lincoln Way™ App_ which is now just called **Lincoln™ App**.
> 
> It might become confusing for new users and this documentation. I haven't adjusted the complete documentation concerning the rebranding yet.
>
> So if you are using a mobile app with your Ford before 2026, then you will be familiar with the term _FordPass_. All **new users**: Please don't get confused, even if you read all the time about _FordPass_, your _FordPass account_, or your _FordPass registered vehicle_, all this is **now** called just **Ford™** (but except for that naming, everything stays the same).
>
> ### The Lincoln Way™ App is now Lincoln™App
> So the same applies for new *Lincoln™ App* users: Please note, in the past the App was called _The Lincoln Way™ App_, so when ever you read about _The Lincoln Way™ App_, then this is referring to your **Lincoln™ App**.

---
> [!TIP]
> ## FordConnect Query _an alternative HA Integration_
> When you _just_ want to access (read-only) data from your Ford vehicle, then you can also use the [FordConnect Query integration](https://github.com/marq24/ha-fordconnect-query) instead.
>
> Using FordConnect might be for you a better choice if you have issues with getting the required access token for this Fordpass integration (exacting it via the developer tools of your browser).
> 
> While the access-token-acquire-process is (IMHO) much simpler in the FordConnect integration, the registration of _application API credentials_ in the _EU/UK/NorthAmerica Ford Developer Portal_ is required for this one. This process is also fully documented, but could be considered also as _a bit more complex_ than you might be used to, from other HA integration you are using so far.
>
> When you are unsure which one to choose, what are the main differences and the interoperability between the two integrations, then please read the [short comparison between the both of the integrations](https://github.com/marq24/ha-fordpass/blob/main/doc/FORDPASS_VS_FORDCONNECT.md) and then make your final decision.

---

> [!NOTE]
> Even if this integration was initially forked from [@itchannel and @SquidBytes](https://github.com/itchannel/fordpass-ha), the current version is a complete rewrite and is __not compatible__ with the __original FordPass integration__.
> 
> I have been continuously working on improvements of the integration in the past month, especially on the compatibility with the latest Home Assistant versions and apply clean code standards. I hope this effort will make it much easier for other developers to understand how the communication with the Ford backend works and how to extend/adjust the integration in the future.
>
> This is a __cloud push integration__, which means that the data is pushed from Ford backend systems to Home Assistant via a websocket connection — so you receive data as it changes. __No polling__ (in a certain interval) __is required anymore__.
> 
> It would be quite gentle if you could consider supporting the development of this integration by any kind of contribution — TIA

---

> [!NOTE]
> My main motivation comes from the fact that I own a Ford Mustang Mach-E 2023, and I wanted to have a Home Assistant integration that just works with my car. I will focus on the features that are available for electrical vehicles, but of course I will try not to mess up the features for petrol or diesel vehicles.

<!-- [If you like to support me with this challange: Please see also the _I need you_ section](https://github.com/marq24/ha-fordpass#i-need-you) -->

---

> [!IMPORTANT]
> ## Unusual Integration Setup 
> Status Quo in summer 2026: This integration requires an unusual setup process to be able to access the data of your vehicle. This is because Ford has changed (once again) the access policies to the required backend APIs (and revoked the access to the APIs for individual developers).
> 
> The current implementation is based on API calls the original FordPass™/The Lincoln Way™ App (for Android & iOS) performs, and it's some sort of reverse engineered.
> 
> This approach implies that when Ford is going to change something in their none-public/undocumented API, it's quite likely that the integration will break instantly.
> 
> __It's impossible to predict__ when this will happen, but __I will try__ to keep the integration up-to-date and working __as long as possible__, since I drive a Ford myself.
> 
> ## Fetch & Store FordPass™/The Lincoln Way™ Access Token
> During the integration setup, you will be guided through the process to obtain an access token for your vehicle in the context of your FordPass™/The Lincoln Way™ account.
> 
> This should be a _one-time process_, and the access token will be stored in a file outside the custom integration directory (This is to prevent the access token from being deleted during updates of the integration itself). As already explained, I can't give any guarantee that this process will work in the future.
> 
> **The overall setup process is described in short in the [Installation section](https://github.com/marq24/ha-fordpass?tab=readme-ov-file#installation-instructions-3-steps) below, and in detail in the [linked documentation](./doc/OBTAINING_TOKEN.md)**.
>
> Since the end of May 2026 [@JosephBlock](https://github.com/JosephBlock) is offering a tool to make the token acquire process much simpler. So if you are struggling with the documented details (and don't mind installing an additional _3rd party_ tool), then the free available [tool called 'fordapp-handler' from Joseph's GitHub repository](https://github.com/JosephBlock/fordapp-handler) can be an alternative.

---

## Requirements
1. Your car must have the latest onboard modem functionality and have been registered/authorized with the FordPass™/The Lincoln Way™ application.<br/><br/>
2. You need a Home Assistant instance (v2024.12 or higher) with the [HACS](https://hacs.xyz/docs/use/#getting-started-with-hacs) custom integration installed.<br/><br/>
3. You __must have removed any other previously installed FordPass integration from your Home Assistant instance__, especially the original FordPass integration from @itchannel and @SquidBytes, __before you can use this fork of the integration__. [See also the '_incompatibility_' information](https://github.com/marq24/ha-fordpass?tab=readme-ov-file#this-fork-is-not-compatible-with-the-original-fordpass-integration-from-itchannel-and-squidbytes).

> [!IMPORTANT]
> This is a HACS custom integration — not a Home Assistant Add-on. Don't try to add this repository as an add-on in Home Assistant.
> 
> The IMHO simplest way to install this integration is via the two buttons below ('_OPEN HACS REPOSITORY ON MY HA_' and '_ADD INTEGRATION TO MY HA_').


## Comparison of ha-fordpass and ha-fordconnect-query integrations
There is another Home Assistant integration for Ford Vehicles called [ha-fordconnect-query](https://github.com/marq24/ha-fordconnect-query). When you are unsure which one to choose, what are the main differences and the interoperability between the two integrations, then please read the [short comparison between the both of the integrations](https://github.com/marq24/ha-fordpass/blob/main/doc/FORDPASS_VS_FORDCONNECT.md) and then make your final decision.


## Installation Instructions (3 Steps)
### Step 1. HACS: add the Integration

[![Open your Home Assistant instance and adding repository to HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=marq24&repository=ha-fordpass&category=integration)
<!--
1. In HA HACS, you need to add a new custom repository (via the 'three dots' menu in the top right corner).
2. Enter https://github.com/marq24/ha-fordpass as the repository URL (and select  the type `Integration`).
3. After adding the new repository, you can search for `fordpass` in the search bar.
-->
1. Search for `fordpass` in the search bar - __Important__ there is already another HACS fordpass integration — Please make sure to select the 'correct' one **Ford™ (aka FordPass) support for EV/PHEV/Petrol/Diesel Ford & Lincoln Vehicles** with the description: _Ford™ (aka FordPass) integration for Home Assistant - support for EV/PHEV/Petrol/Diesel Ford & Lincoln Vehicles [optimized for EV's & EVCC]._.
2. Install the 'correct' (aka 'this') fordpass integration (v2026.8.2 or higher).
3. Restart HA.

### Step 2. Setup the Integration

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=fordpass)

7. After the restart go to  `Settings` -> `Devices & Services` area
8. Add the new integration `FordPass` and follow the instructions:<br/>
   You will need to provide:
   - Your __FordPass™/The Lincoln Way™ Email__/Account 
   - __Select a FordPass™/The Lincoln Way™ Region__ (that is currently supported by the integration)

> [!IMPORTANT]  
> The region you are going to select __must match__ the region for which you have __registered your FordPass™/The Lincoln Way™__ account.
>
> While for some countries there is a cross-region support in place (like for European countries and North America), there are other regions where an account registered in a specific country __can't__ be used in another region. E.g. an Ford account registered with the Ford domain in Australia (ford.com.au) can not be used with the USA domain (ford.com).
>
> For vehicles registered in **Vietnam** select the region _Vietnam_ and use your mobile number in the format `+84...` (without the initial 0) as username. Ford accounts in Vietnam have their own login page - with 'Rest of the World' the login works, but no vehicle will be found.
>
> So if your country is not listed in the integration, and you follow the recommendation to register a sperate account to be used with the integration, then [__register this second account at the ford.com domain__](https://www.ford.com/#$userCreateAccount), since this ensures that you can use the Integration with the 'Rest of the World' Region setting.

### Step 3. The hard part — the **Token Setup**
The actual token request requires an external browser to finally get the FordPass™/The Lincoln Way™ access token. [Yes this is for sure quite an unusual process when setting up a HA integration, but it's the only way to get the token right now]

**If you are struggling with this step (and don't mind installing an additional _3rd party_ tool), then [Joseph Block's fordapp-handler](https://github.com/JosephBlock/fordapp-handler) can be an alternative.**

Please follow the steps:
1. Copy the URL listed in the first input field
2. Open a new/separate browser (with enabled developer tools) and paste the copied URL it into this second browser instance (you might like to use a private/incognito window for this)
3. In this second browser: Enter your FordPass™/The Lincoln Way™ credentials (again) and press the login button
4. Watch the developer tools Network-tab till you see the `?code=` request (this request will fail, but this error is not important). This `?code=` request contains the required access token as a URL parameter.
5. Copy the full `Request-URL` from this `?code=` request from the browser's developer tools and paste it in the HA integration setup Token field [you must copy the complete URL - so ist must start with `fordapp://userauthorized/?code= ... ` (or `lincolnapp://userauthorized/?code= ... `)]

More details (how to deal with the browser developer tools) to get your token can be found in the [additional 'obtaining token document'](./doc/OBTAINING_TOKEN.md).


## Usage with EVCC

[All information, how to use this integration as provider for Ford EV data can be found in a separate section in this repository.](./doc/EVCC.md)

<!--
## Charge Control of your EV

Currently, the integration supports to pause and unpause an EV charging session. This is done by a switch in the Home Assistant UI. The switch will be available for all PHEV and BEV vehicles.

> [!NOTE]
> I (marq24) must admit that I have not fully understood how the charging control works in detail, since I have not yet found a way to start a charging session via the Ford API. The commands the FordPass™ App sends to the Ford backend are quite confusing for me.
> 
> So please don't be disappointed if the charging control does not work as expected, there might be a general misunderstanding on my site, how the current FordPass™ APP is intended to control the charging process of the vehicle.
> 
> But what works at least for me is, then when the vehicle is plugged in and the wallbox has started to charge my car that the new switch is toggled to it's `ON` state. When I then use the switch, the charging process is paused and the switch is toggled to `OFF`. When I toggle the switch `ON` again, the charging process resumes — so it seems to work somehow. 
> 
> Unfortunately (at least for me) the switch (and the API commands underneath) __can't__ start a charging session. This seems to be some sort of consequent, since I can't do this via the FodPass App either.
-->


## Charge Control of your EV

Charge control of your EV is experimental. The Integration can (try to) start a charging session via the Ford backend, but this will only work with supporting charging stations (wallboxes) - e.g., Ford Charge Station Pro (FCSP), and only if the vehicle is plugged in. If the vehicle is not plugged in, the button will be disabled.

So do not expect that the charging control will work with all charging stations. Personally, I use [evcc.io to control the charging](https://evcc.io/) of my Ford Mustang Mach-E.


## Use of a separate FordPass™/The Lincoln Way™ account is recommended

> [!TIP]
> It's recommended to use a separate FordPass™/The Lincoln Way™ account for this integration. This is to prevent any issues with the FordPass™/The Lincoln Way™ account being locked due to the polling of the API.

Here is a short procedure how to create and connect a second account (for FordPass™):

1. Create a new FordPass™ account (via the regular Ford website) with a different email address (and confirm this account by eMail). All this can be done via a regular web browser.<br/>__It's important that you can access this eMail account from your mobile phone where the FordPass™ App is installed__ (we need this in step 6).
2. On a mobile Device: Open the FordPass™ app (logged in with your original account), then you can select `Settings` from the main screen (at the bottom there are three options: `Connected Services >`, `Location >` & `Settings >`)
3. On the next screen select `Vehicle Access` (from the options: `Phone As A Key >`, `Software updates >` & `Vehicle Access >`)
4. Select `Invite Driver(s) Invite` and then enter the next screen the eMail address of the new account you created in step 1. 
5. Now you can log out with your main account from the FordPass™ app and log-in again with the new account (created in step 1).
6. Wait till the invitation eMail arrives and accept the invitation with the button at the bottom of eMail.<br/>__This step must be performed on the mobile device where the FordPass™ app is installed!__ (since only on a mobile device with installed FordPass™ you can open the acceptance-link of this eMail)
7. Finally, you should now have connected your car to the new FordPass™ account.
8. You can now log out again of the FordPass™ app with your second account and re-login with your original FordPass™ account.
9. You can double-check with a regular browser that the car is now accessible with the new account by web.

If accepting the invitation doesn't work or results in a blank screen in the Ford app, try adding the vehicle by VIN to the new account first, then accepting the invite.

## Multi-Vehicle Support

When you have __multiple__ vehicles registered in your FordPass™/The Lincoln Way™ account, then in the FordPass™/The Lincoln Way™ App you must first select the vehicle you want to use, before you can access any data or functionality of this vehicle. __The same limitation is also true__ for this Home Assistant integration.

The main reason for this restriction is the fact that the FordPass™ App and this integration make use of a websocket connection to the Ford backend, which is some sort of bound to a single vehicle at a time.

So you have three options to use multiple vehicles in Home Assistant with this integration:
1. **Use multiple FordPass™ accounts**: You can create a separate FordPass™ account for each of your vehicles and then add each account as a separate integration in Home Assistant. This way you can use multiple vehicles in Home Assistant that do not have any influence on each other [my personal recommendation].

2. **Use different Regions**: If you have multiple vehicles, you can create for each of the vehicles a separate Region (and create a new access token per Region).

3. **Have _only one_ vehicle _active_ in Home Assistant**: If you have multiple vehicles in your FordPass™ account, you can activate only use one of the vehicles at a time in Home Assistant. This means that you must first deactivate the current active vehicle in HA (deactivate the device) and then activate the new vehicle you want to use. This approach is quite similar to the way how FordPass™ App deals with multiple vehicles in your FordPass™ account, but probably that's not what you want.


## Services

### Clear Tokens
If you are experiencing any sign-in issues, please try clearing your tokens using the "clear_tokens" service call.

### Poll API (local refresh) — also available as a button in the UI
This service allows you to sync the data of the integration (read via the websocket) with the Ford backends by manually polling all data. This can become Handy if you want to ensure that HA data is in sync with the Ford backend data.

### Request Update (remote refresh) — also available as a button in the UI
This service will contact the modem in the vehicle and request to sync data between the vehicle and the ford backends. **Please note that this will have an impact on the battery of your vehicle.**


> [!Note]
> ### Not every Ford is the same 
> Sounds a bit strange — but the EV Explorer or EV Capri (European models) are based on a platform from Volkswagen. As a consequence, not every sensor will be available for these vehicles, since the Ford backend does not provide the corresponding data for these vehicles [e.g. 12V battery, RC seats, or the target charge level].


## Sensors
**Sensors may change as the integration is being developed**
~~Supports Multiple Regions~~

| Sensor Name                        | Petrol/Diesel | (P)HEV | &nbsp;(B)EV&nbsp; |
|:-----------------------------------|:-------------:|:------:|:-----------------:|
| Odometer                           |       ✔       |   ✔    |         ✔         |                 
| Battery (12V)                      |       ✔       |   ✔    |         ✔         |            
| Oil                                |       ✔       |   ✔    |         ✔         |   
| Tire Pressure                      |       ✔       |   ✔    |         ✔         |            
| GPS/Location Data (JSON)           |       ✔       |   ✔    |         ✔         |                 
| Alarm Status                       |       ✔       |   ✔    |         ✔         |
| Status Ignition                    |       ✔       |   ✔    |         ✔         |          
| Status Door                        |       ✔       |   ✔    |         ✔         |              
| Window Position                    |       ✔       |   ✔    |         ✔         |    
| last refresh (timestamp)           |       ✔       |   ✔    |         ✔         |
| Speed                              |       ✔       |   ✔    |         ✔         |
| Gear Lever Position                |       ✔       |   ✔    |         ✔         |
| Indicators/Warnings                |       ✔       |   ✔    |         ✔         |
| Temperature Coolant                |       ✔       |   ✔    |         ✔         |
| Temperature Outdoors               |       ✔       |   ✔    |         ✔         |
| RC: Status Remote Start[^1][^2]    |       ✔       |   ✔    |         ✔         |
| RC: Remaining Duration[^1][^2]     |       ✔       |   ✔    |         ✔         |
| FordPass Messages                  |       ✔       |   ✔    |         ✔         |
| Belt Status                        |       ✔       |   ✔    |         ✔         |
| (Deep)Sleep Mode                   |       ✔       |   ✔    |         ✔         |
| Revolution / Engine Speed          |       ✔       |   ✔    |         ?         |
| Fuel Level (can be > 100%)         |       ✔       |   ✔    |                   |
| Temperature Engine Oil             |       ✔       |   ✔    |                   |
| Status Diesel System               |       ✔       |   ✔    |                   |
| AdBlue Level                       |       ✔       |   ✔    |                   |
| EV-Data collection                 |               |   ✔    |         ✔         |
| EV Plug Status                     |               |   ✔    |         ✔         |
| EV Charging information            |               |   ✔    |         ✔         |
| State of Charge (SOC)              |               |   ?    |         ✔         |
| EV Energy Consumption (last trip)  |              |   ?    |         ✔         |
| EV Last Charging Session           |              |   ?    |         ✔         |
| EVCC status code ('A', 'B' or 'C') |               |   ?    |         ✔         |
| Yaw Rate                           |       ✔       |   ✔    |         ✔         |
| Acceleration (X-Axis               |       ✔       |   ✔    |         ✔         |
| Status Brake Pedal                 |       ✔       |   ✔    |         ✔         |
| Brake Torque                       |       ✔       |   ✔    |         ✔         |
| Accelerator Pedal Position (%)     |       ✔       |   ✔    |         ✔         |
| Status Parking Brake               |       ✔       |   ✔    |         ✔         |
| Torque at Transmission             |       ✔       |   ✔    |         ✔         |  
| Status Wheel Torque                |       ✔       |   ✔    |         ✔         |
| Cabin Temperature                  |       ✔       |   ✔    |         ✔         |

Many sensors provide more detail information as attributes of sensors. These attributes are available by:

#### since HA 2026.2:
click on the 3 dot's (upper right corner) menu of the sensor in the HA UI and then select `Attributes` from the menu.

![image](./images/012_ha2026.2.png)

#### before HA 2026.2:
expanding the panel at the bottom of the sensor view (marked by green border).

![image](./images/012_ha2025.png)

You can find more details about the individual sensors when accessing your HA via `http://[your-ha-ip-here]/developer-tools/state` and then selecting the individual sensor from the dropdown list, then you can see all the attributes of the sensor.

Based on these attributes, you can create your own template sensors or automations in Home Assistant.


## Buttons / Switches / Other

| Type                | Sensor Name                                         | Petrol/Diesel | (P)HEV/BEV |
|:--------------------|:----------------------------------------------------|:-------------:|:----------:|
| Button              | Remote Sync (Car with Ford backend)                 | ✔             | ✔          |
| Button              | Local Sync (Ford backend with HA)                   | ✔             | ✔          |
| Lock                | Lock/Unlock Vehicle[^1]                             | ✔             | ✔          |
| Switch              | ~~Guard Mode (Only supported cars)~~                |               |            |
| Button              | Start charging[^4]                                  |               | ✔          |
| Switch              | PAUSE/UNPAUSE charging[^5]                          |               | ✔          |
| Switch              | Auto SoftwareUpdates[^1]                            | ✔             | ✔          |
| DeviceTracker       | Vehicle Tracker[^1]                                 | ✔             | ✔          |
| Select              | Zone Lighting (experimental)[^1]                    | ✔             | ✔          |
| Switch              | RC: Start (❄/☀)[^1][^2]                             | ✔             | ✔          |
| Button              | RC: Extend Time[^1][^2]                             | ✔             | ✔          |
| Select (was Number) | RC: Climate Temperature (❄/☀)[^1][^2]               | ✔             | ✔          |
| Switch              | RC: Steering Wheel Heating[^1][^2]                  | ✔             | ✔          |
| Select              | RC: Seat (❄/☀) front/rear & left/right[^1][^2][^3]  | ✔             | ✔          |
| Switch              | RC: Rear Defrost[^1][^2]                            | ✔             | ✔          |
| Switch              | RC: Windshield Heating[^1][^2]                      | ✔             | ✔          |
| Select              | Target charge level(s)[^6]                          |               | ✔          |

[^1]: Must be supported by the vehicle. If not supported, the entity will not be available in the UI.
[^2]: _RC_ stands for 'Remote Control'.
[^3]: There are four controls — one for each seat. Depending on your vehicle configuration you can select 'Heating Level I-III' and 'Cooling Level I-III' for each seat individually. Please note that not all vehicles support the full set of featured (e.g., only heating) and/or that there might be only the front seats available.
[^4]: The 'Start charging' button will only work with supporting charging stations (wallboxes) - e.g., Ford Charge Station Pro (FCSP), and only if the vehicle is plugged in. If the vehicle is not plugged in, the button will be disabled.
[^5]: Once the charging process has been started, the switch allows you to pause and unpause the charging process. It's not possible to actually start a charging session via this switch — you must use the _EV Start_-button for this! The switch will be toggled to `ON` when the vehicle is plugged in and the wallbox has started to charge the car. When you toggle the switch `OFF`, the charging process will be paused, and when you toggle it `ON` again, the charging process will resume.
[^6]: In FordPass™ App you can create _Target Charge Locations_ — Based on the previous DC charging locations (this functionality was also new for me).<br/>
   This integration will create up to three select entities — one for the first three of these locations. You can select the target charge level for each of these locations [some sort of strange option list: 50%, 60%, 70%, 80%, 85%, 90%, 95% & 100%]. The target charge level will be used when you start a charging session, e.g., via the _EV Start_-button.
   If you don't have any target charge locations configured in FordPass™, then this entity will not be available in Home Assistant.<br/>
   The entities for the second and third 'charge locations select'-entities are disabled by default, but you can enable them in the integration.


## Contributing

Bug reports, technical findings and contributions are welcome.

Before opening a feature request or pull request, please read my [contribution guidelines](CONTRIBUTING.md).

### Want to report an issue?

Please use the [GitHub Issues](https://github.com/marq24/ha-fordpass/issues) for reporting any issues you encounter with this integration. Please be so kind before creating a new issues, check the closed ones if your problem has been already reported (& solved).

### Get Diagnostic data from the Integration (incl. API response data)

The integration allows you to fetch diagnostic data. This is a collection of information from the integration itself, as well as it contains the last API responses from the Ford backend. This will help you (or at least me) to find some unplausible data that might cause issus in the integration. The diagnosis data is **cleaned automatically from any personal data** (like your VIN) - so it _should_ be **safe to post the content** in an issue.

Getting the diagnostic data is a default action in home assistant it can be accessed from the device details page – look for the "Download diagnostic" button.

![image](./images/013_diag.png)

### How to create DEBUG log output?

To speed up the support process, you might like to already prepare and provide DEBUG log output. In the case of a technical issue, I would need this DEBUG log output to be able to help/fix the issue. There is a short [tutorial/guide 'How to provide DEBUG log' here](https://github.com/marq24/ha-senec-v3/blob/main/docs/HA_DEBUG.md) — please take the time to quickly go through it.

For this integration, you need to add:
```
logger:
  default: warning
  logs:
    custom_components.fordpass: debug
```

### Additional considerations before reporting an issue

If you miss entities or functionality, please check if there is any data available in the FordPass™/The Lincoln Way™ App. If there is no data available in the FordPass™/The Lincoln Way™ App, then there might be good reasons why there is no data available for this integration either. Please be aware that not all vehicles support all features, so it's possible that some entities are not available for your vehicle.

You can enable the __Log API responses to local HA filesystem__ in the integration configuration. This will log all API responses to the local HA filesystem, which can be helpful for any data debugging purposes. The log files will be stored in the `.storage/fordpass/data_dumps` directory of your Home Assistant installation.

![image](./images/011.png)

When you create an issue, please consider:
- the data can contain sensitive information  do not post any of the files in the issue.
- you can email me the files directly (please include a link to the GitHub issue).


## I need You!

In the past month I have asked various Ford owners to support the development of this integration by providing access to their vehicle data. This has helped a lot to improve the integration and to ensure that it works with various Ford models (EV's, PHEV's, Petrol and Diesel vehicles).

Currently, I do have (IMHO) enough different vehicles to test the integration. If this situation is going to change, I will ask again for your support – typically in the [discussion area of this repository](https://github.com/marq24/ha-fordpass/discussions).

In the meantime, it would be very kind if you would consider supporting the ongoing development efforty by a donation [via revolut][revolut] | [via wero][wero] | [via paypal][paypal], [buying some coffee][buymecoffee] or become [a GitHub sponsor][ghs], where the last one is my personal favourite.

<!-- This might be a quite unusual request, but I would like to ask you to consider supporting the testing of this integration by granting me access to your car data. 

It's correct that this implies that you are willing to share your vehicle data (like the location) with me and I would __fully understand if you are not willing to do so__. But at least it must be allowed to ask. Since I can't afford to buy another Ford vehicle (nor do I actually have the space), it would be great if I would be able to test (besides with my EV, also) PEV's, DIESEL and GAS vehicles with this integration.

You can do this by adding my FordPass™/The Lincoln Way™ account to your existing vehicle as it's described here in the section [Use of a separate FordPass account is recommended](https://github.com/marq24/ha-fordpass?tab=readme-ov-file#use-of-a-separate-fordpassthe-lincoln-way-account-is-recommended).

So if you are willing to help, please send me a short eMail and I will send you my FordPass™/The Lincoln Way™ account eMail address, so you can add me to your vehicle (and can accept your invite). You can end the sharing at any time by removing my account from your vehicle in your FordPass™/The Lincoln Way™ app. -->


## Supporting the development
If you like this integration and want to support the development, please consider supporting me on [![github][ghsbadge]][ghs] [![Wero][werobadge]][wero] [![wise][wisebadge]][wise] [![Revolut][revolutbadge]][revolut] [![PayPal][paypalbadge]][paypal] [![BuyMeCoffee][buymecoffeebadge]][buymecoffee]

> [!WARNING]
> ## This fork is **not compatible** with the original FordPass integration from @itchannel and @SquidBytes
> Before you can use this fork with your vehicle, you must have removed the original FordPass integration from HA and you should delete all configuration entries. Please be aware that it's quite likely that a configuration can be disabled!
>
> When the integration detects a configuration entry that was not generated by this fork you might get additional warnings in your HA log.
> ### Incompatible changes:
> - The VIN has been added to all the entity names, to ensure that names stay unique in HA when you have multiple vehicles.
> - The sensor attribute names do not contain spaces anymore to make post-processing easier. Additionally, all the attribute names are now using camelcase. This means that all attributes start with a lower-case character (don't let you fool by the HA user interface, which always will show the first character as upper-case).
> - The access-token(s) is stored outside the custom integration folder
>
> ### Additional enhancements:
> - This is now a cloud __push__ integration, which means that the data is pushed to Home Assistant via a websocket connection. This is a major improvement over the original integration, which was a cloud __pull__ integration.
> - Additional Sensors for EV/PHEV vehicles
> - Buttons to local/remote refresh data in HA
> - Sensor to provide EVCC-Charging state [see evcc.io website for details](https://evcc.io)
> - Translation of Entity names (DE/EN)
> - Code cleanup and refactoring


## Credits
- [@crowedavid](https://github.com/crowedavid) — David, who is great support here in the community and has provided a lot of feedback and ideas for improvements. Also, he has provided various HA automations and template sensors for this integration. Thanks a lot for your support David!
- https://github.com/itchannel/fordpass-ha — Original fordpass integration by @itchannel and @SquidBytes


### Credits (of the original integration)
- https://github.com/SquidBytes — EV updates and documentation
- https://github.com/clarkd — Initial Home Assistant automation idea and Python code (Lock/Unlock)
- https://github.com/pinballnewf — Figuring out the application ID issue
- https://github.com/degrashopper — Fixing 401 error for certain installs
- https://github.com/tonesto7 — Extra window statuses and sensors
- https://github.com/JacobWasFramed — Updated unit conversions
- https://github.com/heehoo59 — French Translation


[hacs]: https://hacs.xyz
[hacsbadge]: https://img.shields.io/badge/HACS-default-blue.svg?style=for-the-badge&logo=homeassistantcommunitystore&logoColor=ccc

[hainstall]: https://my.home-assistant.io/redirect/config_flow_start/?domain=fordpass
[hainstallbadge]: https://img.shields.io/badge/dynamic/json?style=for-the-badge&logo=home-assistant&logoColor=ccc&label=usage&suffix=%20installs&cacheSeconds=15600&url=https://analytics.home-assistant.io/custom_integrations.json&query=$.fordpass.total

[ghs]: https://github.com/sponsors/marq24
[ghsbadge]: https://img.shields.io/github/sponsors/marq24?style=for-the-badge&logo=github&logoColor=ccc&link=https%3A%2F%2Fgithub.com%2Fsponsors%2Fmarq24&label=Sponsors

[buymecoffee]: https://www.buymeacoffee.com/marquardt24
[buymecoffeebadge]: https://img.shields.io/badge/buy%20me%20a-coffee-blue.svg?style=for-the-badge&logo=buymeacoffee&logoColor=ccc&link=https%3A%2F%2Fwww.buymeacoffee.com%2Fmarquardt24

[buymecoffee2]: https://buymeacoffee.com/marquardt24/membership
[buymecoffeebadge2]: https://img.shields.io/badge/coffee-subs-blue.svg?style=for-the-badge&logo=buymeacoffee&logoColor=ccc&link=https%3A%2F%2Fbuymeacoffee.com%2Fmarquardt24%2Fmembership

[paypal]: https://paypal.me/marq24
[paypalbadge]: https://img.shields.io/badge/paypal-me-blue.svg?style=for-the-badge&logo=paypal&logoColor=ccc&link=https%3A%2F%2Fpaypal.me%2Fmarq24

[wero]: https://share.weropay.eu/p/1/c/6O371wjUW5
[werobadge]: https://img.shields.io/badge/_wero-me_-blue.svg?style=for-the-badge&logo=data:image/svg%2bxml;base64,PHN2ZwogICByb2xlPSJpbWciCiAgIHZpZXdCb3g9IjAgMCA0Mi4wNDY1MDEgNDAuODg2NyIKICAgeG1sbnM9Imh0dHA6Ly93d3cudzMub3JnLzIwMDAvc3ZnIgo+CiAgPGcKICAgICBjbGlwLXBhdGg9InVybCgjY2xpcDApIgogICAgIHRyYW5zZm9ybT0idHJhbnNsYXRlKC01Ny4zODE4KSI+CiAgICA8cGF0aAogICAgICAgZD0ibSA3OC40MDUxLDMwLjM1NzQgYyAwLDAgLTAuMDE4NSwwIC0wLjAyNzgsMCAtNC4zMTg0LDAgLTcuMzQ2MiwtMi41NzY5IC04LjY0NjEsLTUuOTg4NyBIIDk5LjA2OTggQyA5OS4zMDU3LDIzLjA4NDkgOTkuNDI4MywyMS43NzExIDk5LjQyODMsMjAuNDQxIDk5LjQyODMsOS43NTY3MyA5MS43Mzc1LDAuMDEzODc4NyA3OC40MDUxLDAgdiAxMC41MjcgYyA0LjM0MzksMC4wMTE2IDcuMzQxNiwyLjU4MzcgOC42Mjc2LDUuOTg4NyBoIC0yOS4yOTcgYyAtMC4yMzM2LDEuMjgzNyAtMC4zNTM5LDIuNTk3NiAtMC4zNTM5LDMuOTI3NiAwLDEwLjY5MTMgNy43MDAyLDIwLjQ0MzQgMjAuOTk1NSwyMC40NDM0IDAuMDA5MywwIDAuMDE4NSwwIDAuMDI3OCwwIHYgLTEwLjUyNyB6IgogICAgICAgZmlsbD0iI0NDQ0NDQyIvPgogICAgPHBhdGgKICAgICAgIGQ9Im0gNzguMzc3NCw0MC44ODQ0IGMgMC40NTEsMCAwLjg5NTEsLTAuMDEzOSAxLjMzNDYsLTAuMDM0NyAyLjcwMTcsLTAuMTM2NSA1LjE1MzUsLTAuNjgwMSA3LjMzOTMsLTEuNTU2NyAyLjE4NTgsLTAuODc2NyA0LjEwNTcsLTIuMDgxOCA1LjczODcsLTMuNTM5MSAxLjYzMywtMS40NTczIDIuOTgxNSwtMy4xNjQzIDQuMDI3LC01LjA0NDkgMC45NTA2LC0xLjcwOTQgMS42NDQ1LC0zLjU1OTkgMi4wNzk0LC01LjQ5MTMgSCA4Ni42NzIgYyAtMC4yNDk4LDAuNTE1OCAtMC41NDEzLDEuMDA4NSAtMC44NzQ0LDEuNDY4OCAtMC40NTU2LDAuNjI5MSAtMC45ODk5LDEuMjAwNSAtMS41OTYsMS42OTMyIC0wLjYwNiwwLjQ5MjcgLTEuMjg2LDAuOTA5IC0yLjAzNTQsMS4yMzA2IC0wLjc0OTUsMC4zMjE1IC0xLjU2NiwwLjU0ODIgLTIuNDQ5NSwwLjY2MTUgLTAuNDMwMywwLjA1NTUgLTAuODc0NCwwLjA4NzkgLTEuMzM0NywwLjA4NzkgLTIuNzUwMiwwIC00Ljk3NzYsLTEuMDQ3OCAtNi41NjY3LC0yLjY4NzggbCAtNy45NDc2LDcuOTQ3OCBjIDMuNTM2NiwzLjIyOTIgOC40NDI2LDUuMjY0NyAxNC41MTY2LDUuMjY0NyB6IgogICAgICAgZmlsbD0idXJsKCNwYWludDApIgogICAgICAgc3R5bGU9ImZpbGw6dXJsKCNwYWludDApIiAvPgogICAgPHBhdGgKICAgICAgIGQ9Ik0gNzguMzc3NywwIEMgNjcuMTAxNiwwIDU5Ljg1MDIsNy4wMTMzNyA1Ny45MDcyLDE1LjY2OTEgSCA3MC4wOTcgYyAxLjQ1NzIsLTIuOTgxNyA0LjMyNzcsLTUuMTQyMSA4LjI4MDcsLTUuMTQyMSAzLjE1MDMsMCA1LjU5NTIsMS4zNDYyIDcuMTkzNSwzLjM4MTggTCA5My41OTA1LDUuODg5MiBDIDkwLjAwNzYsMi4zMDE1NSA4NC44NTY1LDAuMDAyMzEzMTIgNzguMzc1MywwLjAwMjMxMzEyIFoiCiAgICAgICBmaWxsPSJ1cmwoI3BhaW50MSkiCiAgICAgICBzdHlsZT0iZmlsbDp1cmwoI3BhaW50MSkiIC8+CiAgPC9nPgogIDxkZWZzPgogICAgPGxpbmVhckdyYWRpZW50CiAgICAgICBpZD0icGFpbnQwIgogICAgICAgeDE9IjkyLjc0MzY5OCIKICAgICAgIHkxPSIxOC4wMjYxOTkiCiAgICAgICB4Mj0iNzQuNzU0NTAxIgogICAgICAgeTI9IjQwLjMxMDIiCiAgICAgICBncmFkaWVudFVuaXRzPSJ1c2VyU3BhY2VPblVzZSI+CiAgICAgIDxzdG9wCiAgICAgICAgIG9mZnNldD0iMC4wMiIKICAgICAgICAgc3RvcC1jb2xvcj0iI0NDQ0NDQyIKICAgICAgICAgc3RvcC1vcGFjaXR5PSIwIi8+CiAgICAgIDxzdG9wCiAgICAgICAgIG9mZnNldD0iMC4zOSIKICAgICAgICAgc3RvcC1jb2xvcj0iI0NDQ0NDQyIKICAgICAgICAgc3RvcC1vcGFjaXR5PSIwLjY2Ii8+CiAgICAgIDxzdG9wCiAgICAgICAgIG9mZnNldD0iMC42OCIKICAgICAgICAgc3RvcC1jb2xvcj0iI0NDQ0NDQyIvPgogICAgPC9saW5lYXJHcmFkaWVudD4KICAgIDxsaW5lYXJHcmFkaWVudAogICAgICAgaWQ9InBhaW50MSIKICAgICAgIHgxPSI2MS4yNzA0MDEiCiAgICAgICB5MT0iMjMuMDE3Nzk5IgogICAgICAgeDI9Ijc5Ljc1NDUwMSIKICAgICAgIHkyPSI0LjUzNDI5OTkiCiAgICAgICBncmFkaWVudFVuaXRzPSJ1c2VyU3BhY2VPblVzZSI+CiAgICAgIDxzdG9wCiAgICAgICAgIG9mZnNldD0iMC4wMiIKICAgICAgICAgc3RvcC1jb2xvcj0iI0NDQ0NDQyIKICAgICAgICAgc3RvcC1vcGFjaXR5PSIwIi8+CiAgICAgIDxzdG9wCiAgICAgICAgIG9mZnNldD0iMC4zOSIKICAgICAgICAgc3RvcC1jb2xvcj0iI0NDQ0NDQyIKICAgICAgICAgc3RvcC1vcGFjaXR5PSIwLjY2Ii8+CiAgICAgIDxzdG9wCiAgICAgICAgIG9mZnNldD0iMC42OCIKICAgICAgICAgc3RvcC1jb2xvcj0iI0NDQ0NDQyIvPgogICAgPC9saW5lYXJHcmFkaWVudD4KICAgIDxjbGlwUGF0aAogICAgICAgaWQ9ImNsaXAwIj4KICAgICAgPHJlY3QKICAgICAgICAgd2lkdGg9IjE3Ny45MSIKICAgICAgICAgaGVpZ2h0PSI0MSIKICAgICAgICAgZmlsbD0iI2ZmZmZmZiIKICAgICAgICAgeD0iMCIKICAgICAgICAgeT0iMCIgLz4KICAgIDwvY2xpcFBhdGg+CiAgPC9kZWZzPgo8L3N2Zz4=

[revolut]: https://revolut.me/marq24
[revolutbadge]: https://img.shields.io/badge/_revolut-me_-blue.svg?style=for-the-badge&logo=revolut&logoColor=ccc&link=https%3A%2F%2Frevolut.me%2Fmarq24

[applepay]: https://revolut.me/marq24
[applepaybadge]: https://img.shields.io/badge/_apple-pay_-blue.svg?style=for-the-badge&logo=applepay&logoColor=ccc&link=https%3A%2F%2Frevolut.me%2Fmarq24

[wise]: https://wise.com/pay/me/matthiasm1046
[wisebadge]: https://img.shields.io/badge/_wise-me_-blue.svg?style=for-the-badge&logo=wise&logoColor=ccc&link=https%3A%2F%2Fwise.com%2Fpay%2Fme%2Fmatthiasm1046