# Changelog

## 0.14.1

- Let an entry skip background Light LC controller reads while continuing
  to poll its other light models (#12). LC polling is on by default.
- Report whether the latest light refresh completed and record scheduled
  sensor-property replies and timeouts in diagnostics.

## 0.14.0

- Add an optional Bluetooth advertisement signal diagnostic sensor (#10).
  It reads Home Assistant's connectable advertisement cache, shows RSSI,
  scanner source and measurement time, and marks readings at least three
  minutes old as stale. It is disabled by default and sends no Bluetooth requests.
- Load the English translation catalog from `translations/en.json` so Home
  Assistant can use it for this custom integration.

## 0.13.2

- If the Spot DUO SC model list times out, try binding the standard Sensor
  Server on each known element of a lamp provisioned by Home Assistant.
  Keep only confirmed bindings and read their sensor values. Diagnostics
  retain the model list timeout and any per-element errors.
- A Spot DUO SC on firmware 9.1.27 returned initial motion and illuminance
  readings and exposed both entities. Later sensor updates and native
  motion-triggered lighting with an active BLE connection still need testing.

## 0.13.1

- Discover standard Sensor Servers on the Spot DUO SC (product 6994) from
  the model list reported by the lamp. For lamps set up by Home Assistant,
  bind a reported Sensor Server and read its values during normal setup.
  Valid readings can create entities through the existing sensor discovery.
- Report the discovered models and any errors in `runtime.sensor_model_discovery`.
  A failed discovery leaves light control usable. Spot DUO SC sensor readings
  and native motion behavior during an active BLE connection still need
  hardware verification.

## 0.13.0

- Add opt-in polling of learned SIG sensor properties after the RS5100
  hardware feedback in #9. Successful manual Sensor Gets remember valid
  property names in a separate HA cache; enabled polling can also learn late
  SIG reports and survives restarts without changing declared discovery.
- Keep passive observed-value discovery non-polling by default (#10). The
  new option is off initially. Its loop can wait for later properties without
  needing another reload, while an empty plan generates no sensor traffic.
- Use one unfiltered Get per learned element/cycle, including elements with
  both SIG and vendor models. Serialize sensor reads, yield between elements
  to light commands and leave idle/offline reconnection to the existing owner.
  Preserve unrelated declared vendor reads and the L810's existing loop.
- Allow sensor intervals from 2 seconds; retain the 90-second default. The
  cycle is sequential and the interval follows its completion, so timeouts
  extend the real cadence. Short pulses can still be missed, and long-term
  Bluetooth load at two seconds is not established by the reported test.
- Expose the effective plan as `runtime.sensor_polling_properties` and record
  learned Get outcomes as `runtime.sensor_reads` with reason `poll`. Timeouts
  retain confirmed readings; unknown reports do not manufacture a motion clear.
- Clear learned capabilities on an explicit model/sensor rescan. Keep Mesh
  keys, bindings, subscriptions, publications and native timings unchanged.
- Peter reports a successful native full/basic/off cycle with v0.12.0; an
  actual recovery from disabled automation remains unconfirmed because its
  two mode flags were already enabled in his recovery-button test.

## 0.12.0

- Add explicit buttons for every bound LC controller, including nodes with
  no discovered motion/presence entity (#9). Resume automatic lighting reads
  the current modes and enables LC mode and occupancy input with confirmed
  replies. Ordinary main-light on/off retains its existing manual behavior.
- Add Start native light cycle: after enabling the modes, send a confirmed
  LC Light On event to the controller. The lamp runs its native configured
  timing; no HA motion simulation, lightness override or turn-off timer is
  introduced. This needs a hardware retest on the RS PRO 5100 SC.
- Add a diagnostic Read sensor values button for bound SIG Sensor Servers.
  Read each element once without binding models or changing publications.
  Valid received properties use the existing observed-value discovery;
  unavailable motion is not inferred from light state or manufactured.
- Record before/after mode states, action phase, acknowledgements and errors
  under `runtime.lc_actions`, and raw one-shot Sensor Status replies under
  `runtime.sensor_reads`. Preserve current transition state when LC reports
  an on target while present state is still off.
- Controls follow proxy availability and remove their listeners on unload.
  Sensor exposure and native timing behavior remain firmware-dependent;
  no guaranteed real-time motion feed or complete hardware cycle is claimed.

## 0.11.1

- Address wehape1808's product 7586 / firmware 8.1.29 report (#10): discover
  valid, already received properties even when the declared sensor-property
  list is empty, both during platform setup and when later reports arrive.
- Share discovery between sensor and binary-sensor platforms, retain existing
  unique IDs, require a bound SIG Sensor Server or STEINEL Sensor Extension,
  and avoid duplicate entities. False motion and zero lux are valid first
  values; unknown, malformed or unsupported reports do not create entities.
- Use coordinator Mesh availability for property sensors. Clear cached entity
  state/attributes when a value disappears or becomes unknown, rather than
  keeping a stale available state based only on advertisement reachability.
- Remove discovery listeners on unload. Observed values do not change the
  declared property list or start extra sensor requests, connections,
  publication changes or motion-clear timers.
- RSSI freshness semantics and the locally modified Pi-proxy lifecycle remain
  separate follow-up topics. The reported retail SKU is not independently
  verified; the final upstream fallback still needs a hardware retest.

## 0.11.0

- Fix separate LC-controller light feedback (#9): poll Light LC OnOff only
  for LC-only elements and ignore their Generic OnOff control-point status
  when updating the LC light entity. Differing replies no longer alternate
  the same HA state within a poll cycle. Physical main-light feedback remains
  independent; LC machine state need not equal the lamp's actual brightness.
- Add an opt-in direct Light Lightness publication for imported nodes. Read
  the primary bound 0x1300 model first; configure only an unassigned target,
  using this entry's reserved HA sender and selected AppKey index, period 0.
  Preserve every existing target, including manually configured HA targets.
- Save the original/expected publication before sending a Set. When the
  option is disabled, clear only the publication created by this entry whose
  full configuration is unchanged. Preserve external edits and retry failed
  or uncertain changes after reconnection; validate complete acknowledgements.
- Retain the selected AppKey index for new imports. Older entries require
  the original index explicitly for this option; never assume index 0.
- Add raw Generic/LC/Lightness status debug logging for hardware comparisons.
  Polling and manual refresh remain available. Direct publication is off by
  default; no new model bindings, subscriptions, resets or key changes.

## 0.10.2

- Refresh physical light states on existing healthy connections every 30
  seconds, independently of sensor discovery (#9). Imported lamps without
  status publications can now report automatic dimming and switching off
  without reloading the entry. Configure the interval or set it to 0 to
  disable background light reads.
- Support `homeassistant.update_entity` on individual light entities for
  an immediate read without reloading. Explicit refreshes may reconnect;
  background polling never wakes an idle-disconnected or unavailable node.
- Serialize light reads and writes to prevent competing requests from
  consuming each other's acknowledgements. Stop a background cycle between
  queries when a light command is waiting. Cancel polling tasks on unload.
- Validate response shapes, retain confirmed state on missing replies and
  expose per-element read timestamps, source and errors in diagnostics under
  `runtime.light_state_reads`. Mesh group lights remain assumed-state entities.
- Use only bound model Gets with the existing AppKey; preserve imported
  keys, bindings, subscriptions, publications and lamp automation settings.

## 0.10.1

- Expose live connection diagnostics while initial setup is still running
  (#9): phase, outer attempt/limit and the last failure's phase, exception
  type, message and timestamp. Distinguish missing devices, backend selection,
  GATT establishment, Proxy service discovery, notification subscription,
  Mesh IV synchronization and proxy-filter initialization.
- Include passive/connectable advertisement snapshots, connectable-history
  presence and Home Assistant's connection-reachability explanation even
  before a runtime coordinator exists. Advertisement reception alone does
  not prove a usable GATT path or an available connection slot.
- Avoid multiplying the connector's exhausted-slot retries by the outer
  integration retry count; cached entries load offline and retry in the
  background. Other transient connection errors still retry normally.
- Clean up failed/cancelled connection attempts and failed setup, including
  failures before Proxy subscription. Preserve the original connection error
  if disconnect cleanup also fails.
- This improves diagnosis and retry handling; RS5100 product 7509 / firmware
  4.2.29 still needs hardware feedback. No changes to Mesh keys or bindings.

## 0.10.0

- Integrate molbrich-home's contribution from #8: native Mesh group control,
  L 830 SC SIG illuminance, operating-mode and Generic OnPowerUp selectors,
  an optional second L 830 SC reached through the Mesh, and faster startup.
- Group lights use unacknowledged, repeated messages and expose an assumed
  state. Their light state is independent of LC mode; normal lamp/group off
  commands do not explicitly change automation settings.
- A separate permanent-light switch controls only the explicitly configured
  lamps with acknowledged commands. Off explicitly returns them to LC/motion
  automation. Partial failures are errors, never fabricated confirmations;
  unknown/mixed states remain unknown.
- Restrict remote composition mirroring to identical L 830 SC lamps; document
  the same-firmware/AppKey-binding requirement. Validate the complete remote
  element range against local elements, HA senders and other configured nodes.
- Load cached devices without blocking HA bootstrap and apply options saved
  during setup. Preserve entity-registry entries during pending discovery and
  prevent metadata/sequence writes from causing premature reloads.
- Hardware testing is still needed for the final control changes, L 830 scene
  selection (especially scene 7), and OnPowerUp writes. No changes to imported
  keys, bindings, subscriptions or publications. GitHub Actions stays disabled.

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
