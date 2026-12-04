# Changelog

## 0.9.0.6

- The group light is now a dimmable permanent light: turning it on (with a
  brightness) sets that lightness and confirms the automatic light control
  off on every known lamp; its state follows the reported Light LC mode.
  Turning it off switches back to sensor automatic as before.

## 0.9.0.5

- Permanent light: a missed confirmation from the lamp reached through the
  Mesh is retried once; if it still fails, the group message has reached the
  lamp and its intended mode is shown.

## 0.9.0.4

- The remote lamp device no longer passes the deprecated `via_device`.

## 0.9.0.3

- Fix: the group light and the permanent-light switch no longer use the
  reserved entity attribute `group` (Home Assistant refused to add the switch).
- Options saved while an entry is still connecting are applied by a reload
  once setup has finished.

## 0.9.0.2 (fork: second lamp via Mesh, permanent light)

- New option **Second lamp through the Mesh** (primary unicast address, e.g.
  `0002`). The other lamp of the same model is read and written through this
  node's connection and gets its own device ("… Mesh 0x0002") with light,
  light control, motion, lux, LC settings and switches. Its element layout is
  mirrored from the connected lamp.
- L 830 SC daylight sensor: the plain SIG Sensor Server element is now read
  with SIG Sensor Get and exposed as an illuminance sensor.
- **Operating mode** select (fully automatic, semi-automatic, switch mode,
  Nightmatic, sensor Nightmatic) for the L 830 SC, per lamp.
- **Power-on behaviour** select (off, on, restore) per lamp (Generic OnPowerUp).
- **Permanent light** switch: on = all lamps on at full lightness, automatic
  light control off; off = lamps off and automatic light control plus motion
  input back on. Uses the group address when configured.
- Switching the group light or a lamp's light off now hands the lamp back to
  its sensor (automatic mode on), because direct light control leaves it.
- No stored keys or existing unique IDs change; leaving the new option empty
  keeps the previous behaviour.

## 0.9.0.1 (fork: group control)

- New option **Mesh group address** (hex, e.g. `C000`). When set, the device
  gets an additional light entity "Group (0xC000)" that switches and dims every
  lamp subscribed to that group. The command is sent through this node's
  existing proxy connection and relayed by the native Mesh, so lamps that Home
  Assistant cannot reach directly still follow (like the group button in the
  STEINEL Connect app).
- Uses unacknowledged Generic OnOff / Light Lightness Set, repeated once with
  the same TID. The group entity's state is assumed and restored after restart.
- No change to existing entities, bindings or stored keys. Leaving the option
  empty disables the feature.
- Faster Home Assistant startup: while Home Assistant is still starting, a
  lamp with a known composition loads its entities immediately (unavailable)
  and connects in the background, instead of holding up the bootstrap
  ("Waiting on integrations") for minutes on a weak Bluetooth link. After
  startup, setup and reloads connect as before.

## 0.9.0

- Integrate friend66-bier's L 270 SC (product 7643, firmware 4.1.29)
  contribution from #7: discover the separate SIG illuminance element and
  query its lux value with an unfiltered Sensor Get.
- On HA-provisioned L 270 devices, bind the sensor servers and configure their
  native motion/lux publications to Light LC at 4/10-second intervals. Publish
  Light Lightness state changes back to the HA source address.
- Verify complete binding and publication replies, including element, model,
  target and publication parameters. Ignore unrelated/late acknowledgements.
- Read publications on setup and reconnection, write only when they differ,
  and expose verification errors through device diagnostics instead of relying
  on permanent one-time flags.
- Preserve imported AppKey bindings and publications; imported L 270 devices
  only read the standard lux sensor if it is already bound.
- The reported LC-setting resets and persistent daylight-on state still need
  hardware logs and follow-up investigation.

## 0.8.1

- Remove the GitHub Actions workflow and validation badge. Validation remains
  available through the documented local lint, formatting and test commands.
- Load a provisioned or imported node with a known composition even when the
  first proxy connection fails: entities start unavailable, the reconnect
  monitor keeps retrying, and the entry reloads once the node is reached,
  instead of staying in setup retry with Home Assistant's growing back-off.
- Fail commands fast while that deferred setup is pending, so entities do not
  queue their own connection attempts during platform setup.

## 0.8.0

- Merge the startup fix from #5: reconnect, sensor polling and timers run as
  config-entry background tasks and are cancelled on unload, without blocking
  Home Assistant bootstrap (#2).
- Replace the deprecated device-registry lookup with an entry-scoped lookup.

- Support the L 810 SC's separate standard motion and illuminance elements,
  unfiltered lux reads, fast background motion polling, and Sensor Status
  forwarding to its native Light LC controller.
- Add L 810 sensor range/sensitivity and operating-profile controls, fade/delay
  settings, and recovery of a confirmed daylight threshold when firmware
  reports its placeholder value.
- Reserve L 810 Mesh sequence blocks on disk before use, retaining upstream
  beacon/IV handling and imported model bindings.
- Confirm operating-profile and sensor-setting writes before displaying them,
  preserve both motion zones during edits, and localize the new controls.
- Keep automatic threshold recovery disabled for imported devices and maintain
  the IV synchronization boundary when using reserved sequence numbers.

## 0.7.1

- Decode Sensor Extension Format A/B headers correctly so no-motion reports
  clear motion entities instead of leaving them on Detected.
- Match sensor replies by element, opcode and property, handle unknown values,
  and add raw sensor values to diagnostics.
- Fix one-time model and sensor rescans when no other options change.

## 0.7.0

- Expose the existing Light LC settings when the controller and occupancy
  sensors are on different elements of the same lamp, as on the L40 SC.
  Motion or presence detection is sufficient; a separate lux reading is not
  required. Plain lamps without detected occupancy sensing remain excluded.
- Add localized configuration entities for main/basic brightness and duration,
  the light threshold, automatic light control and motion automation. Property
  controls require a bound LC Setup Server; setup only reads existing settings.
- Serialize configuration requests and validate the echoed Property ID so
  concurrent initialization cannot assign one property's reply to another.
- Decode full-scale lightness as 100%, retain acknowledged values after edits,
  and update configuration entities from live status messages and connectivity.
- Include received LC properties and modes in device diagnostics.

## 0.6.3

- Synchronize imported Mesh IV state from authenticated Secure Network and
  Mesh Private beacons before configuring the proxy or sending commands.
- Install the Mesh notification handler before subscribing so an immediate
  initial beacon is not lost. Persist verified IV state without resetting the
  source address or sequence number, and reject stale IV state.
- Handle the IV Update flag: send with the previous IV Index while an update
  is active and decrypt current/previous-index responses with their own nonce.
- Report a clear connection error when traffic has a mismatching IVI and no
  authenticated beacon can be received, instead of running all sensor probes.
- Include verified beacon and transmit-IV state in device diagnostics.

## 0.6.2

- Serialize complete GATT Proxy PDUs so simultaneous access messages and
  transport acknowledgements cannot interleave their SAR fragments.
- Add a concurrency regression test and verify network encryption and
  decryption against an official Bluetooth Mesh wire-format test vector.

## 0.6.1

- Keep sensors and other entities available when a light command's status reply
  times out while the BLE connection remains active. Report the failed command
  as a Home Assistant error instead of an unhandled timeout.
- Wake background reconnection after transport errors and replace a failed
  connection before accepting the next command.
- Name secondary LC-only elements as light controls with their Mesh address,
  and avoid restoring unsupported Light Lightness values on these elements.
- Add credential-free Mesh receive counters to diagnostics, distinguishing
  other NetKeys, IVI mismatches, failed authentication and accepted messages.

## 0.6.0

- Declare all test dependencies for consistent local and CI runs, including
  Voluptuous for configuration-flow tests.
- Import already provisioned devices from a STEINEL Connect Mesh JSON export.
  Existing keys, unicast addresses and model bindings are reused without
  resetting or provisioning the lamp, preserving native groups and settings.
- Select the exported device and its bound AppKey, with a separate Home
  Assistant source address and explicit IV Index and sequence state.
- Keep imported model bindings unchanged during setup, reload and model rescans.
- Expose secondary Light LC elements from imported compositions as lights.

## 0.5.0

- Fixed STEINEL Sensor Extension replies whose echoed Property ID was
  previously interpreted as the motion value.
- Exposed motion as a binary motion sensor and added ambient illuminance.
- Added unsolicited Sensor Extension status processing for faster motion and
  presence updates.
- Added Light LC controls for motion automation, main light, basic light,
  timing and the light threshold.

## 0.3.0

- Query on/off, lightness, colour temperature and HSL state immediately after
  connecting so light entities no longer start as `unknown` when the device
  answers its supported model status requests.
- Added an optional idle-disconnect mode that releases scarce Bluetooth proxy
  slots after a configurable delay. Persistent connections remain the default
  for the fastest command response.

## 0.2.2

- Use a registry-backed tracker entity so reachability appears directly on the
  corresponding STEINEL device page in Home Assistant.

## 0.2.1

- Added a Bluetooth `device_tracker` entity for every configured STEINEL
  device. It reports `home` while its Mesh Proxy connection is usable and
  `not_home` while the device is unreachable or reconnecting.

## 0.2.0

- Added automatic background reconnection with exponential backoff.
- Made provisioning retries, command timeouts, sensor polling and brightness
  restoration configurable.
- Added repeated Provisioning Invite handling and reset repair guidance.
- Added credential-redacted Home Assistant diagnostics.
- Detect supported STEINEL sensor properties before creating entities.
- Expanded protocol, composition, segmentation and error-handling tests.
- Added GitHub validation and restored Home Assistant brand assets.

## 0.1.0

- Initial Bluetooth Mesh provisioning, proxy, light and sensor support.
