# Platinum Elite cloud protocol

These notes come from reverse-engineering the Platinum Elite Android app, v1.3.1
(`com.ada_mobile_reactnative`). The app is React Native and ships as Hermes
bytecode v96. It was decompiled with **hermes-dec 0.1.8** (P1sec, from PyPI),
which supports v96 out of the box. A 2023 MQTT capture from a working prototype
fills in some details.

Confidence markers used below:

- **(code)**: read directly from the decompiled app logic.
- **(capture)**: seen in real traffic in 2023.
- **(inferred)**: worked out from how the UI uses a value. Confirm it on a live system.

All of the state handling is cloud-side. The app never talks to the wall tablet
directly. It only reads and writes AWS IoT named shadows on the tablet's thing.

---

## 1. Auth flow

Constants **(code)**, all unchanged from earlier notes:

| Item | Value |
|---|---|
| Region | `ap-southeast-2` |
| Cognito user pool | `ap-southeast-2_aER3nWWfc` |
| User pool app client | `14hn3i7d3f8pdrm88fj45op5d7` (no secret) |
| Identity pool | `ap-southeast-2:dd5ce0f5-183e-4db2-8233-f6b7940a3f5b` |
| REST API (Amplify name `adaauthmobile`) | `https://f8q3pdb1gb.execute-api.ap-southeast-2.amazonaws.com/dev` |
| IoT endpoint | `wss://a2bfe64qqwklvp-ats.iot.ap-southeast-2.amazonaws.com/mqtt` (SigV4-signed WebSocket) |

Steps:

1. **Self sign-up (first run only)** **(code)**. The app makes up its own account:
   - username = `<deviceUniqueId>_<Date.now() ms>`, for example `0123456789abcdef_1700000000000`;
   - password = a random string from `generatePassword()`, with a fixed `1A$` mixed in to satisfy the pool's password policy;
   - `Auth.signUp({username, password})`, then `Auth.signIn({username, password})`.

   The app stores the credentials in the keychain. There's no email or
   phone step, and the pool must auto-confirm. Later launches call `signIn` only.
   Amplify v6 defaults to the `USER_SRP_AUTH` flow.
2. **Identity credentials**. Amplify `fetchAuthSession()` swaps the user-pool tokens
   for identity-pool credentials. The app uses `identityId` from this session in pairing.
   Token and credential refresh is standard Amplify, with no custom logic in the app.
3. **Attach the IoT policy** **(code)**. `GET /auth` on the `adaauthmobile` API, signed
   with SigV4 using the identity credentials (Amplify REST `get`, empty options). The app
   expects HTTP 200 (log message: "Policy attached!"). Any other status throws
   `attachIotPolicy: unexpected status …`. There's no request body and the response body isn't used.
4. **MQTT connect** **(code + capture)**: client id `mobile_<username>`, WebSocket
   SigV4 using the identity credentials, no MQTT username or password.
5. **After pairing** **(code)**, the app disconnects and reconnects
   (`reconnectForPolicyChange`, log: "Pairing successful, disconnecting client to update policy").
   The server-side policy is updated to include the new tablet thing, and the old
   connection doesn't pick it up. An integration should do the same thing after it pairs.

---

## 2. Topics

`<client>` = `mobile_<username>`. `<thing>` = tablet thing name, such as `tablet_12345_1700000000000`.

| Direction | Topic | Payload | Purpose |
|---|---|---|---|
| pub | `ada/mobile/tablet` | `{}` | List paired tablets **(code)** |
| sub | `ada/mobile/<client>/tablet/res` | `{"tablets": ["<thing>", …]}` | Reply to the list **(code + capture)** |
| pub | `ada/mobile/pair` | see §4 | Pair using a 6-digit code shown on the tablet |
| sub | `ada/mobile/pair/<username>/<code>/res` | see §4 | Pair result |
| pub | `ada/mobile/device/unpair` | `{"tabletThing": "<thing>"}` | Unpair this phone from a tablet **(code)** |
| sub | `ada/mobile/<client>/device/unpair` | `{"tabletName": "<thing>", …}` | Tablet removed us; the app drops that tablet **(code)** |
| pub | `$aws/things/<thing>/shadow/name/<shadow>/get` | `{}` | Initial fetch |
| sub | `$aws/things/<thing>/shadow/name/<shadow>/get/accepted` | full shadow doc | Initial state, from `state.reported` |
| sub | `$aws/things/<thing>/shadow/name/<shadow>/get/rejected` | error | (capture) |
| sub | `$aws/things/<thing>/shadow/name/<shadow>/update/accepted` | partial doc | Live updates. The app only uses `state.reported` when it's present |
| pub | `$aws/things/<thing>/shadow/name/<shadow>/update` | `{"state":{"desired":{…}}}` | All commands |

`<shadow>` is one of `system`, `zones`, `ac` or `timers` (the app's `Shadows` enum).

The app does **not** subscribe to `/update/delta` or `/update/documents`.
`update/accepted` messages that carry only `desired` (our own echoes) are ignored. Only
`reported` changes from the tablet change the UI. There are no other custom `ada/*`
command topics. All control goes through shadow `desired`.

Default tablet display name: the app splits the thing name on `_`. Users can rename a
tablet locally, but the name isn't sent to the cloud.

---

## 3. Shadow schemas (`state.reported`)

Every temperature is in **°C**. The app's °C/°F switch (`isCelsius`, default true) only
changes the display, using `F = C*9/5+32`. The app also contains `decidegreesToCelsius`
(`/10`) and `decidegreesToFahrenheit` helpers, but nothing calls them. So the shadows
should hold plain degrees, not tenths. **Confirm live.**

Sentinel: `4294967295` (0xFFFFFFFF, an unset uint32) means "none" for ids such as
`currentFavourite`, `colorId` and `imageId`.

### 3.1 `system`

Fields from `DefaultSystemState` / `useSystemHook` / `useErrorsHook` **(code)**:

| Field | Type | Meaning |
|---|---|---|
| `isOn` | bool | **Master power.** The home-screen power button toggles this |
| `systemMode` | string | Install type, see `SystemModeEnum` below. Changes how the UI behaves |
| `hybridMode` | int | In `MODE_HYBRID` the displayed AC mode comes from here instead of `ac.mode` |
| `temperature` | number | System or reference temperature (°C) **(inferred)** |
| `status` | string | Default `"OFF"`. Other values unknown |
| `connected` | bool | Whether the tablet is online **(inferred)** |
| `lastConnected` | timestamp | **(inferred)** |
| `favourites` | object | `{ "favourites": [ {"id": int, "name": str, …}, … ] }` (stored scenes) |
| `currentFavourite` | int | Active favourite id, or 0xFFFFFFFF |
| `simpleTimer` | object | `{isActive, isSimpleTimerActive, simpleTimerMinutes, timestamp}`. `timestamp` is unix seconds when the timer fires |
| `features` | object | Feature flags keyed by name, e.g. `features.simpleTimer: bool` |
| `hasError` | bool | Damper controller fault |
| `ductSensorFault` | bool | Duct sensor fault (ignored in BASIC) |

`SystemModeEnum` (string values): `MODE_UNKNOWN`, `MODE_ERROR`, `MODE_FULL`,
`MODE_FULLISH`, `MODE_BASIC`, `MODE_HYBRID`. FULL and FULLISH show AC errors and
handle the power button differently (see §4.1). In BASIC the AC setpoint and temperature aren't shown.

### 3.2 `ac`

Fields from `DefaultACState` / `useACHook` **(code)**:

| Field | Type | Meaning |
|---|---|---|
| `isOn` | bool | AC unit on (separate from `system.isOn`) |
| `mode` | int | See the mode enum below |
| `fanSpeed` | int | See the fan enum below |
| `setPoint` | number | Target °C. The UI rounds to an integer, step 1 |
| `referenceTemp` | number | Current / reference temperature °C **(inferred)** |
| `name` | string | Default `"Air Conditioner"` |
| `model` | string | Default `"Unknown"` |
| `configuredModes` | int[] | Mode ids this unit supports |
| `configuredSpeeds` | int[] | Fan speed ids this unit supports |
| `coolingMin` / `coolingMax` | number | Default 16 / 30 |
| `heatingMin` / `heatingMax` | number | Default 16 / 30 |
| `autoMin` / `autoMax` | number | Optional. If missing, the cooling limits apply in AUTO |
| `errorCode` | int | >0 means an AC fault. The UI shows `[code] Air Conditioner Fault` |
| `errorMsg` | string | Fault text |
| `isAvailable` | bool | False means an `INTESIS_FAULT` (gateway to the AC unreachable) |

Setpoint limits: HEAT uses heatingMin/Max. AUTO uses autoMin/Max, falling back to
cooling. Everything else uses coolingMin/Max. The setpoint is hidden in DRY and FAN and when `isOn` is false.

**Mode enum** (`MODE_*`): `-2` OFF, `-1` ERROR, `0` AUTO, `1` HEAT, `2` DRY, `3` FAN, `4` COOL.

**Fan speed enum** (`FAN_SPEEDS`): `0` Auto, `1` Low, `2` Med, `3` High, `4` Turbo.

Displayed AC temperature (`acTemperature`): in FULL/FULLISH it's `round(setPoint)` (or
null in DRY, FAN or off). In HYBRID it's the average `autoTemperature` of zones in set-temperature mode.

### 3.3 `zones`

Layout **(code)**:

```json
{
  "zoneIds": [1, 2, 3],
  "zone-1": { …zone object… },
  "zone-2": { … }
}
```

The zone count is `zoneIds.length`, so it's dynamic. The app reads each zone from the key `zone-<id>`.

Zone object fields, from `EmptyZone` defaults and `useZoneHook`:

| Field | Type | Meaning |
|---|---|---|
| `id` | int | Zone id (matches the `zoneIds` entry) |
| `name` | string | User-set zone name |
| `isOn` | bool | Zone open/active |
| `mode` | bool/int | `ZONE_MANUAL` = 0/false (damper %); `ZONE_SET` = 1/true (temperature control). The default is `false`, and the app toggles it with `!mode`, so expect booleans |
| `manualPosition` | int | Damper %, 0–100 (used in manual mode). Any whole number is accepted; the damper settles at the nearest tenth |
| `autoTemperature` | number | Zone setpoint °C, step 1, limited to the AC hook's min/max (used in set mode) |
| `temperature` | number or null | Measured zone temperature °C. Shown with 0 or 1 decimal places |
| `isLoaded` | bool | The app sets this; it seems to mark that the data has arrived |
| `isSetup` | bool | Zone is configured |
| `colorId`, `imageId` | int | UI icon and colour, 0xFFFFFFFF = none |
| `zoneModel` | int | Default 2. Meaning unknown |
| `positionLevel` | int | Actual damper position in tenths (0–10), reported by the tablet |
| `eePromAddressID` | ? | Controller-internal |
| `isReliefActive` | bool | Zone is currently acting as a relief/spill zone |
| `isSelectedRelief` | bool | Zone is configured as the relief zone |
| `hasWiredSensor` / `hasRFSensor` | bool | Sensor type present |
| `hasError` | bool | Damper fault |
| `hasWiredSensorError` / `hasRFSensorError` / `hasLowBatteryError` | bool | Sensor faults |

Zone error priority in the app: `hasError` → DAMPER, then RF low battery → LOW_BATTERY,
then RF sensor error → RF_SENSOR, then wired sensor error → WIRED_SENSOR.

### 3.4 `timers`

Capture (2023, empty): `{"timers": [], "id": []}`.

Timer object **(code, TimerCard)**:

| Field | Type | Meaning |
|---|---|---|
| `id` | int | |
| `enabled` | bool | |
| `action` | string | `SYSTEM_ON`, `SYSTEM_OFF` or `FAVOURITE_ACTIVATE` |
| `data` | int | Favourite id when the action is `FAVOURITE_ACTIVATE` |
| `start_hour`, `start_minute` | int | Local time |
| `days` | int bitmask | Sun 1, Mon 2, Tue 4, Wed 8, Thu 16, Fri 32, Sat 64, WEEKDAYS 128, WEEKEND 256, EVERYDAY 512 |

The app can only enable or disable timers. Creating and editing them happens on the tablet.

---

## 4. Commands

Every command is a publish to `$aws/things/<thing>/shadow/name/<shadow>/update` with
`{"state":{"desired":{…}}}` **(code)**. The app builds `desired` with
`UpdateData(current, patch, diffOnly=true)`. That helper evaluates function-valued patches
against the current value (for example `Toggle = v => !v`), and with `diffOnly` it keeps only the keys
that changed. So `desired` carries **only the changed fields**. The app also updates its
local copy optimistically, then waits for `reported` on `update/accepted`.

### 4.1 Power

- Main power: `system` → `{"isOn": true}` / `{"isOn": false}`.
  `turnOnOff` sends `isOn` even when it hasn't changed.
- Home button in FULL/FULLISH: if `system.isOn` is true **and** `ac.isOn` is false, the app
  sends `ac` → `{"isOn": true}` and leaves system power alone. Otherwise it toggles `system.isOn`. It also clears
  any local simple timer.
- AC power only: `ac` → `{"isOn": true|false}`.

### 4.2 Mode, fan and setpoint (`ac` shadow)

```json
{"state":{"desired":{"mode": 4}}}          // Cool
{"state":{"desired":{"fanSpeed": 2}}}      // Med
{"state":{"desired":{"setPoint": 23}}}     // integer °C, clamp to the per-mode min/max
```

### 4.3 Zones (`zones` shadow)

The key is `zone-<id>`. The value is the changed fields plus `id` and `isLoaded: true`:

```json
{"state":{"desired":{"zone-2":{"isOn": true, "id": 2, "isLoaded": true}}}}
{"state":{"desired":{"zone-2":{"mode": true, "id": 2, "isLoaded": true}}}}            // switch to set-temperature mode
{"state":{"desired":{"zone-2":{"autoTemperature": 22, "id": 2, "isLoaded": true}}}}
{"state":{"desired":{"zone-2":{"manualPosition": 60, "id": 2, "isLoaded": true}}}}    // damper %, any whole number
```

### 4.4 System extras (`system` shadow)

```json
{"state":{"desired":{"currentFavourite": 3}}}                                  // activate a favourite/scene
{"state":{"desired":{"simpleTimer":{"simpleTimerMinutes": 60, "timestamp": 1765250000, "isSimpleTimerActive": true}}}}
{"state":{"desired":{"simpleTimer":{"isActive": false, "isSimpleTimerActive": false}}}}   // clear
```

`timestamp` = now + minutes, as unix seconds. The app only shows the simple timer when
`features.simpleTimer` is truthy. The app passes `includeUnchanged` for `simpleTimer`,
so it sends the whole object.

### 4.5 Timers (`timers` shadow)

```json
{"state":{"desired":{"timers":[{"id": 5, "enabled": false}]}}}
```

Only the toggled timer goes in the array. How the tablet merges an array in `desired` is
unknown. **Confirm live.**

---

## 5. Pairing and unpairing

Pair request **(code + capture)**. Publish to `ada/mobile/pair`:

```json
{
  "code": "123456",
  "identityId": "ap-southeast-2:…",
  "device": {"id": "<username>", "name": "<device name>", "manufacturer": "…",
             "os": "…", "model": "…", "version": "…"}
}
```

Subscribe first to `ada/mobile/pair/<username>/<code>/res`. A successful reply looks like this:

```json
{"topic": "…", "code": "123456", "success": true, "error": false, "errorMsg": null,
 "tabletThingName": "tablet_12345_1700000000000", "serialNumberId": "12345"}
```

When `success` is false, the app treats it as `PAIRING_FAILED`. On success: reconnect MQTT (policy
change), then `get` the four shadows on `tabletThingName`.

Unpair: publish `{"tabletThing": "<thing>"}` to `ada/mobile/device/unpair`. The app also listens
on `ada/mobile/<client>/device/unpair` for tablet-side removal. That message carries `tabletName`.

App error codes (`ERROR_CODES`): 0 NO_AUTH, 1 NO_NETWORK, 2 NO_MQTT_CLIENT, 3 PAIRING_FAILED.

---

## 6. Live findings and open questions

Confirmed against a live system (tablet `versionName` 1.7.1, Daikin VRV/Sky, 6 zones), Dec 2026:

- **Temperatures** are plain °C floats (zone `temperature: 21.5`). Setpoints are integers.
- **Zone `mode`** is a boolean in `reported` (`true` = set-temperature). Zone ids start at **0**.
- **`favourites`** is a plain list `[{"id", "name", "selected"}]`, not nested under `favourites.favourites`.
- **Clearing `desired`:** yes. The tablet echoes the change in `update/accepted` `reported` within about 0.2 s, and `desired` is null afterwards.
- **Zone commands** of the form `{"zone-0":{"autoTemperature":23,"id":0,"isLoaded":true}}` are applied. Leaving out `id` and `isLoaded` is untested.
- **`ac` extras** not seen in the code: `availableModes` / `availableSpeeds`, `system*Min/Max`, `deviceId`, `offset`, `referenceZone`, `alarm`, `isEnabled`.
- **`system` extras:** `ductTemperature`, `timezone`, `lastState`, `lastError`, `hasDamper`, `hasModbus`, `isRunning`, and boot or install flags (`isStarting`, `isInstalling`, …).
- **`system.status` / `lastState`** stay `"RUNNING"` even while the system is off. They describe the controller, not the AC, so `isOn` is the only power indicator.

Recorded while operating the official app (watch log, Dec 2026):

- **System power:**
  - The app sends `system` → `{"isOn": false, "simpleTimer": {"isActive": false, "isSimpleTimerActive": false}}`, and the same with `true` to turn back on.
  - The tablet then reports `ac.isOn` following `system.isOn`, so system power drives AC power.
- **Mode and fan:**
  - Each change is a single `ac` desired field, `{"mode": n}` or `{"fanSpeed": n}`, reported back within 1 s.
  - Every mode 0–4 and fan speed 0–3 was confirmed.
  - `hybridMode` stayed 4 throughout, so it doesn't mirror `ac.mode`. It means something only in `MODE_HYBRID`.
- **Zone damper feedback:**
  - `positionLevel` is the **actual** damper position in tenths (0–10). It moves over several seconds after a change.
  - `isReliefActive` flips on its own as the controller chooses a relief zone.
  - Neither field is ever sent as a command.
- **Manual mode:**
  - `{"zone-1": {"mode": false}}` switches the zone to manual mode, then `{"manualPosition": 71}` is accepted.
  - The app slider isn't limited to multiples of 10; the damper then settles at the nearest `positionLevel`.
- **Switching control mode** (Dec 2026, from the app and from the HA integration):
  - The app sends only `{"zone-N": {"mode": false}}` or `true`, without `id` or `isLoaded`. The integration's version with `id` and `isLoaded` is applied the same way. Both are reported back within about 0.1 s.
  - Switching to percentage keeps the zone's previous `manualPosition` (0 if it was never set, which closes the damper). It doesn't reset or pick a value.
  - Switching back to temperature keeps `autoTemperature`: the tablet reports only the `mode` change.
  - `positionLevel` follows the new manual position about 10 s later.
  - A zone with `isReliefActive` doesn't follow `manualPosition`: with 30% set, its damper went from 10 to 7 tenths. The relief logic overrides the manual setting.
- **Favourites:**
  - `system` → `{"currentFavourite": <id>}` makes the tablet apply the whole scene: `ac` mode and fan, and every zone's `isOn` / `manualPosition` / `autoTemperature`.
  - It also flips `selected` in the `favourites` list.
- **Simple timer:**
  - Start: `{"simpleTimer": {"isSimpleTimerActive": true, "simpleTimerMinutes": 90, "timestamp": <now+90 min, unix s>}}`. The reported `isActive` becomes true.
  - Cancel: `{"simpleTimer": {"isSimpleTimerActive": false, "simpleTimerMinutes": <reset value>}}`.
- **No-op commands:** a zone `isOn` desired that matches the current state gets no `reported` delta back.
- **Setpoint:** `ac` → `{"setPoint": 23}` is confirmed live (sent from the HA integration). The tablet reports it back within about 0.1 s.
- **Policy propagation:** `/auth` returns `{"principal": <identityId>, "policyName": "pair_policy"}` both before and after pairing. For about a minute after pairing, publishing to the tablet's `$aws/...` topics gets the connection dropped. After that it works. The policy is probably scoped per identity on the server.
- **Credential expiry:** an established MQTT connection outlives the temporary identity-pool credentials (normally 1 h) used to sign the WebSocket URL. A connection opened at 13:39 was still receiving updates, and still sending commands that were applied within 0.2 s, after 14:45. The credentials only matter when connecting, so there's no need to reconnect proactively. Only a dropped connection needs a fresh login.

Still open:

1. What do `hybridMode` (seen: 4) and `zoneModel` (seen: 3) mean? What other values can `status` / `lastState` take (e.g. during start-up or faults)?
2. Do `id` and `isLoaded` inside a zone's desired payload matter to the tablet? The app leaves them out when switching `mode` and the tablet still applies it; other fields are untested without them.
3. How does a `timers` desired array merge (by `id`, or does it replace the whole array)?
4. Is `GET /auth` needed on every connect, or only once per identity? The app calls it from the user
   hook (`attachIotPolicy`). The exact call site wasn't found in the decompile.
5. Is `serialNumberId` from pairing used anywhere else? Nothing found.

## 7. Where this came from

Decompiled output (gitignored) is in `scratch/decomp-js/`: `bundle.hasm` (disassembly) and `bundle.js`
(pseudo-JS). Useful anchors in `bundle.js`, searchable by name:
`Original name: useSystemHook`, `useACHook`, `useZonesHook`, `useZoneHook`, `useTimersHook`,
`TimerCard`, `useErrorsHook`, `TabletContextProvider`, `useShadowHook`, `usePairingHook`, `useUserHook`,
`UpdateData`, and the module that defines `MODE_DRY` / `FAN_SPEEDS`.
