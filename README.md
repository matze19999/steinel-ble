<p align="center">
  <img src="https://raw.githubusercontent.com/matze19999/steinel-ble/main/custom_components/steinel_ble/brand/logo.png" alt="STEINEL" height="80">
</p>

<h1 align="center">STEINEL Connect BLE for Home Assistant</h1>

<p align="center">
  <a href="https://github.com/hacs/integration"><img src="https://img.shields.io/badge/HACS-Custom-41BDF5.svg" alt="HACS Custom"></a>
  <a href="https://github.com/matze19999/steinel-ble/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="MIT License"></a>
</p>

A Home Assistant custom integration for local control of **STEINEL Connect**
Bluetooth Mesh devices, including the L 845 C. It supports discovery,
provisioning, on/off and brightness control, and automatically exposes colour
temperature, colour and sensor features when the device implements the
required models.

Communication works through Home Assistant Bluetooth adapters and **ESPHome
Bluetooth proxies**. No cloud account or STEINEL gateway is required.

The protocol was independently reverse-engineered from the official STEINEL
Connect Android app and validated against real hardware. This project is not
affiliated with or endorsed by STEINEL and does not use an official STEINEL
SDK. See [Legal](#legal).

## Features

- **Existing Mesh import** - import a STEINEL Connect App JSON export to use
  already provisioned lamps without resetting them. Groups, scenes, motion
  automation, twilight and basic-light settings remain in the native Mesh.

- **Bluetooth discovery** - devices advertising the Bluetooth Mesh
  Provisioning or Proxy service are discovered automatically by Home
  Assistant.
- **PB-GATT provisioning** - an unprovisioned lamp receives a randomly
  generated NetKey, AppKey and Device Key owned by its Home Assistant config
  entry.
- **Automatic recovery from another mesh** - if a lamp is already provisioned
  into an unknown Bluetooth Mesh network, the integration attempts STEINEL's
  proprietary Global Reset and then provisions the device without requiring
  the old mesh keys.
- **Adaptive model support** - Composition Data is read after provisioning and
  the AppKey is bound only to models actually present on the device. Supported
  models include Generic OnOff, Light Lightness, Light LC, Light CTL and Light
  HSL.
- **Standard Home Assistant light entities** - on/off and brightness are
  available where supported. Colour temperature and HS colour are exposed
  automatically for compatible lamps.
- **Remembered brightness** - turning a lamp off and back on restores the last
  brightness acknowledged by Home Assistant, including devices that otherwise
  return to their configured 100% OnPowerUp level. Acknowledged light state is
  retained across Home Assistant and integration restarts.
- **Optional sensor entities** - devices with the STEINEL Sensor Extension
  model can expose presence, motion, people count, temperature, humidity, CO₂,
  VOC, noise, ambient illuminance, air pressure, dew point, and
  time-since-motion/presence values.
  Unsupported properties remain unavailable. All properties of a device are
  refreshed by one shared polling cycle so they do not establish competing BLE
  sessions; light commands take priority over background polling.
  Sensor data uses the packed Format A/B property headers used by STEINEL's
  app. Both polling replies and live reports update motion, including the
  transition back to clear. Unknown or invalid motion/presence values are
  unavailable rather than being reported as detected.
- **Light LC configuration** - compatible sensor lights expose controls for
  automatic light control, motion automation, main-light brightness and time,
  basic-light brightness and time, and the ambient-light threshold. This
  includes the corresponding functions used by products such as the L 810 SC.
  Controller and sensor models may occupy different Mesh elements, as on the
  L40 SC; a separate ambient-lux sensor entity is not required.
- **Bluetooth proxy support** - connections use Home Assistant's Bluetooth
  stack and
  [`bleak-retry-connector`](https://github.com/Bluetooth-Devices/bleak-retry-connector),
  so an ESPHome proxy such as the XIAO ESP32S3 can provide the BLE connection.
- **Acknowledged state updates** - acknowledged Bluetooth Mesh status messages
  update the entity state in Home Assistant.
- **Initial state retrieval** - after connecting, the integration queries the
  on/off, lightness, CTL and HSL states supported by the element, avoiding an
  `unknown` light state when the device responds.
- **Reachability tracking** - every configured device has a Bluetooth
  `device_tracker` that reports `home` while its Mesh Proxy connection is
  usable or the device has advertised recently. This remains meaningful when
  idle disconnect is enabled and no permanent GATT connection is held.
- **Advertised device information** - product ID, firmware, hardware revision,
  bootloader and device hash are read passively from manufacturer data where
  the firmware advertises them.
- **Proxy connection queue** - connection establishment is serialized across
  STEINEL entries, avoiding simultaneous connection attempts that can exhaust
  a small ESPHome proxy's BLE slots.
- **Guided reset repair** - a failed foreign-mesh reset creates an actionable
  Home Assistant repair that explains the power-cycle timing and retries setup
  immediately after confirmation.
- **Diagnostics and configurable behaviour** - credential-free diagnostics,
  background reconnection, command timeouts, retry counts, sensor polling and
  brightness restoration can be managed from the integration options.

## Installation

This repository is not currently part of the default HACS store. Add it as a
HACS custom repository or install it manually.

### HACS (recommended)

[![Add to HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=matze19999&repository=steinel-ble&category=integration)

The badge requires [HACS](https://hacs.xyz) and the *My Home Assistant*
integration. Alternatively:

1. Open HACS and select the **⋮** menu in the top-right corner.
2. Select *Custom repositories*.
3. Add `https://github.com/matze19999/steinel-ble` as type *Integration*.
4. Find and install **STEINEL Connect Bluetooth Mesh**.
5. Restart Home Assistant.

The integration is then available under *Settings → Devices & services → Add
integration → STEINEL Connect Bluetooth Mesh*. Home Assistant may also offer
it automatically after discovering a compatible device.

### Manual

Copy `custom_components/steinel_ble` into the `custom_components` directory of
your Home Assistant configuration and restart Home Assistant.

## Requirements

- Home Assistant 2026.8 or newer
- A connectable local Bluetooth adapter or ESPHome Bluetooth proxy in range
- A compatible STEINEL Connect Bluetooth Mesh device

If the device requires a 16-byte Static OOB key, enter its 32 hexadecimal
characters during setup. Otherwise leave the field empty to use No OOB
provisioning.

## Setting up a device

1. Power the STEINEL device and keep it within reliable Bluetooth range of the
   adapter or proxy.
2. Open *Settings → Devices & services*. Select the discovered device, or use
   *Add integration → STEINEL Connect Bluetooth Mesh* and enter its Bluetooth
   address.
3. Confirm the device and optionally enter its Static OOB key.
4. The integration provisions the device, reads its Composition Data, adds the
   AppKey, binds its supported models and creates the applicable entities.

Each configured lamp stores its own Bluetooth Mesh credentials in its Home
Assistant config entry. Include Home Assistant's `.storage` configuration in
backups: losing the NetKey, AppKey or Device Key also loses authenticated
access to the provisioned device.

### Device already belongs to another mesh

To keep the existing Mesh, enable **Keep existing Mesh: import STEINEL App
JSON** during manual setup or in the discovered device's setup dialog:

1. Export the network from STEINEL Connect and paste the JSON file's contents
   into the import form.
2. Select the exported node matching the lamp's Bluetooth address and choose
   an AppKey already bound to its models. The app's provisioner is omitted.
3. Reserve a separate, unused unicast source address for this Home Assistant
   entry in the network's address allocation. Enter it as hexadecimal. Do not
   reuse the phone's or a lamp element's address. Each imported HA entry needs
   its own source address, and future provisioners must not allocate it.
4. Enter the network's current IV Index if known, or use 0 as an initial value
   when the export omits it. The integration authenticates Secure Network or
   Mesh Private beacons with the imported NetKey and synchronizes the full
   IV Index before sending commands. Enter the source's next unused sequence
   number as a decimal number. Sequence 0 is suitable only for
   a source that has never transmitted; restoring an old source requires a
   value above every sequence it previously used.
5. Close STEINEL Connect to release its BLE connection, then finish setup.

The integration connects directly to the existing Mesh Proxy. It does not
reset the lamp, add AppKeys, rebind models, change subscriptions, or overwrite
scenes. Only models already bound to the chosen AppKey are exposed. Model
rescans restore these imported bindings and repeat read-only sensor detection.
Control commands and explicit edits of configuration entities still change
the corresponding live device states and settings.

Only the chosen node's credentials, selected AppKey index and model composition are stored; the full
export is not retained. Keys are redacted from diagnostics. Keep exports
private and do not add them to this repository. Finish any ongoing Mesh Key
Refresh before importing. On connection, the integration waits up to ten seconds
for an authenticated beacon. Verified IV state is saved without resetting the
sequence number or source address. During IV Update, the previous index is used
for transmission and both current and previous-index replies are supported.
If no beacon arrives, the configured IV state is used unless incoming traffic
already indicates an IVI mismatch; that case fails with an explanatory connection
error. No index is guessed from IVI alone and a persisted IV Index is never
automatically rolled back. The integration does not reset the lamp.
Re-export and recreate the entry if model bindings
change in the app.

If you prefer to replace the existing Mesh, leave the import option disabled
and follow the reset procedure below.

The integration can reset a provisioned STEINEL device without knowing its
existing mesh keys. The lamp only accepts this command during a short window
after mains power is applied, and it must not already be connected to another
Bluetooth client.

When Home Assistant discovers a provisioned device, the setup dialog displays
the required preparation steps:

1. Completely close the STEINEL app and any other app that may connect to the
   lamp. Merely leaving the app in the background may not be sufficient.
2. Briefly disconnect the lamp from mains power.
3. Restore power and submit the Home Assistant setup form immediately.
4. Home Assistant attempts the Global Reset, waits for the Mesh Provisioning
   service and then continues setup automatically.

If the reset window was missed, remove or reload the failed integration entry
and repeat the power-cycle procedure. Do not open the STEINEL app during this
process.

### Firmware migration from Smart Remote

If the migration reports `DFU WriteFailed`, check which app can still see
the lamp. STEINEL's Smart Remote release notes describe an in-app retry
for products listed in **DFU mode** after a failed update. If STEINEL
Connect lists the lamp as `SfuTg` under **More → Update firmware**, the
manufacturer's migration guide identifies that entry as ready for the
final update in Connect.
[Smart Remote release notes](https://apps.apple.com/gb/app/steinel-smartremote/id1030890617) · [STEINEL migration guide](https://www.steinel.de/out/pictures/ddmedia/ls-quickstart-connect-app-wechsel-von-smart-remote-app-de-en.pdf#page=2)

A passive BLE scan can record the advertised name and service UUIDs for
comparison with a working lamp. `DfuTarg` with Secure DFU (`0xFE59`) is
consistent with a Nordic bootloader in update mode. The name is shared by
different products. If the affected lamps have separate power switches,
check whether the advertisement disappears and returns with each lamp.
Only switch power while no firmware update is running.
[Nordic bootloader name](https://devzone.nordicsemi.com/f/nordic-q-a/61651/changing-dfutarg-name-in-bootloader) · [Secure DFU service](https://docs.nordicsemi.com/r/bundle/nrf5_sdk_v14.1.0/page/lib_dfu_transport_ble.html?contentId=f7GupU_q4iCQzg7c1bkI5w)

If the lamp is missing from both app update screens or the retry fails,
ask STEINEL support about recovery or service for the exact article number.
Include app and phone OS versions, the step that failed, and any advertised
name and service UUIDs. The Home Assistant integration requires the lamp
to run its Mesh firmware.
[STEINEL technical support](https://www.steinel-france.fr/service/contact/)

## Options and diagnostics

### Lamp settings

After updating and restarting Home Assistant, open the lamp under
*Settings → Devices & services → STEINEL Connect Bluetooth Mesh* and expand
its **Configuration** section. Compatible occupancy-sensing lamps expose:

- main-light brightness and duration;
- basic-light brightness and duration;
- the Light LC light threshold;
- automatic light control; and
- motion automation.

Sensor and controller addresses are matched across the same node. Values are
read from the LC controller's own address, not from the sensor element.
Property edits require both the LC Server and LC Setup Server to be bound to
the selected AppKey. The two mode switches only require the LC Server.
Models and bindings imported from the App remain unchanged, and setup does not
turn automation on or overwrite existing settings. Edits are displayed only
after receiving a valid status reply. An unsupported or unreadable property
can remain unavailable without disabling the rest of the device.

Existing entries do not need to be removed or reimported. If occupancy sensing
was not previously detected, use the integration's *Configure → Rescan models
and sensor properties* option once. Standard LC settings are exposed here;
vendor-specific Eco/Nightmatic modes, detection range, scenes and schedules
are not added by this version.

### L 810 SC (product 7801)

Support is based on a lamp running firmware 1.1.30 with four elements:
primary light, Light LC, motion, and illuminance. This device requires standard
Sensor Get messages; illuminance is returned by an unfiltered Sensor Status.
Motion is polled separately because its pulses can be shorter than the shared
sensor polling interval. Motion changes and valid illuminance readings are
forwarded as Sensor Status messages to the separate LC element. The lamp keeps
its native main/basic lighting cycle and daylight threshold. Fast motion polling
keeps the Bluetooth proxy connection active while the integration is loaded.

The L 810 exposes motion range settings for two zones, a raw sensitivity setting
(0–4), and its built-in operating profiles. The zone percentages are not a
verified conversion to metres, and the sensitivity levels are manufacturer
values. Fade-on time and occupancy delay are also exposed. If firmware returns
65535 lx instead of a usable threshold after startup, a previously confirmed
threshold within the entity range can be restored on devices provisioned by
this integration. Imported devices keep setup read-only; the placeholder is
shown as unknown and the threshold can be set explicitly through its control.

For this device, sequence blocks are reserved before use in
`.storage/steinel_ble.sequence.<entry_id>.json`. Keep this journal with Home
Assistant backups. Missing journals apply a one-time recovery gap; an old backup
or deleted journal cannot guarantee replay-safe recovery. Exhaustion fails
explicitly; this allocator does not initiate an IV Update.

Motion, illuminance, daylight blocking, and main/basic lighting were reported
working on the source installation. The combined upstream port is covered by
unit tests but has not yet been tested on the lamp. These observations do not
establish long-term reconnection reliability after a power outage.

### Discovery from received sensor reports

From v0.11.1, motion, presence and numeric sensor entities can also be created
from valid decoded reports when initial property discovery returned an empty
list. This applies to already received data at platform setup and to later
reports. The element must expose a bound SIG Sensor Server or the STEINEL
Sensor Extension. Existing unique IDs are retained and entities are added
only once. False motion and zero lux count as valid values; unknown or
malformed reports do not create entities. Missing/unknown readings become
unavailable, and recent advertising alone does not keep a property sensor
available after its coordinator loses Mesh availability.

The passive fallback only exposes received data. By default it does not
promote observations into the declared property list, trigger sensor polling,
connect another proxy, change publications, or infer a motion-clear timeout.
Existing declared-property polling and light-state polling remain separate.
No reset, reimport or model rescan is required; newly observed properties
appear once a valid report arrives.

This follows wehape1808's report in #10 for product **7586**, firmware **8.1.29**,
advertised as `X-LED Home`. The exact retail SKU was not independently verified.
In a retest with v0.14.0 and Home Assistant 2026.12.2, the stock sensor
platforms reported 2000 lx and a complete motion `off → on → off` cycle.
The installation still used a locally patched Raspberry Pi proxy.
[Hardware report](https://github.com/matze19999/steinel-ble/issues/10#issuecomment-7812949658)

### L 270 SC (product 7643)

The L 270 contribution was tested by its author with firmware 4.1.29. Its
separate illuminance element is read through an unfiltered SIG Sensor Get;
motion continues to use the existing STEINEL Sensor Extension protocol.

For lamps provisioned by this integration, the sensor servers publish motion
every four seconds and illuminance every ten seconds to the lamp's own Light
LC controller. This allows native motion/daylight control to operate without
HA forwarding every sensor reading. The Light Lightness Server publishes
state changes to the HA source address so automatic switching and dimming can
update the light entity while the Bluetooth connection is active.

On setup and reconnection, the integration reads these publication settings
and corrects differences after validating the complete acknowledgement. It
does not depend on stored one-time flags. `model_publications` in device
diagnostics records the target, period, verification result and any error.

Imported lamps retain their app-configured bindings and, by default, publications. Their
lux sensor is read only when the imported AppKey is already bound to its SIG
Sensor Server. Existing entries can be updated without a reset or reimport.

The combined implementation still needs a hardware retest. The contributor's
reported LC-setting resets and a lamp remaining on after reconnection are not
confirmed fixed by this change; the integration does not automatically rewrite
L 270 main/basic light settings or thresholds from remembered HA values.

### Control an existing Mesh group

Start by importing one reachable lamp from the existing Mesh. In the export
JSON, find the group's `name` and `address` in the `groups` list. Set that
address in **Configure → Mesh group address** (`C000` to `FEFF`, hexadecimal)
to add a group light. Use the existing AppKey shared by the subscribed lamp
models. The group light sends Generic OnOff, or Light Lightness when you
specify a brightness. Members must be subscribed to the group for the
corresponding model. The integration uses the existing subscriptions and
shows an assumed group state. Test on/off and the existing wall switch before
adding automations. LC and motion mode settings have separate controls.

For a Netatmo outdoor camera, use the garage camera's **Detected a human** and
**Detected a vehicle** device triggers and target the group light. Before
adding a timed off action, check what the lamps do after a group on command
and whether the action would turn off a manually selected continuous light.
The group state represents the last command sent by Home Assistant.
[Netatmo device triggers](https://www.home-assistant.io/integrations/netatmo/#device-triggers)

Home Assistant can use several active ESPHome Bluetooth proxies. Place one
within BLE range of a lamp in each building that needs a local connection.
On routed networks, add the ESPHome device by IP if discovery is unavailable.
An ESPHome proxy lets Home Assistant reach the local lamp over IP. Delivery
from that lamp to the other group members still depends on the native Mesh
radio path. A group that spans disconnected radio areas needs a local entry
and a group command in each area.
[Home Assistant Bluetooth](https://www.home-assistant.io/connectivity/bluetooth/#bluetooth-proxies) · [ESPHome setup](https://www.home-assistant.io/integrations/esphome/#configuration)

### L 830 SC and Mesh groups (PR #8)

The L 830 SC (product 6939) exposes its daylight sensor as a plain SIG Sensor
Server on the fourth element. The integration reads it with SIG Sensor Get.
Operating modes include automatic, semi-automatic, switch mode, Nightmatic
and sensor Nightmatic. A Generic OnPowerUp selector is also available on
lamps exposing the corresponding bound model.

The optional **Second lamp via Mesh** address is the other lamp's primary
unicast address, not its Bluetooth MAC or the HA sender address. This is
currently supported for two identical L 830 SC lamps (product 6939), with the
same firmware, element layout and AppKey bindings. The remote lamp must be
in the same Mesh. Its composition and sensor capabilities are mirrored from
the connected lamp, not discovered independently. Other models are rejected.
The complete remote element range must not overlap a configured lamp or HA
sender. Leave the field empty to disable it. The remote lamp gets a separate
HA device and does not need its own BLE connection or a second integration
entry. Remove an existing direct entry before assigning it as a remote lamp.

The separate **Permanent light** switch operates only on the configured lamp
and optional remote lamp. On switches them on at full brightness and disables
their LC automation; off switches them off and explicitly enables LC and
motion automation. It does not configure other members of the Mesh group.
Every targeted lamp/controller must acknowledge its change; failed or partial
operations are reported as errors. Unknown or mixed controller states are
shown as unknown rather than restored as a successful command.

The contributor tested group control, sensor reads and permanent light on two
L 830 SC lamps with firmware 2.1.27 and HA 2026.12.0. The final confirmation
handling and separate group/permanent-light controls still need a hardware
retest. L 830 scene changes (particularly scene 7) and OnPowerUp writes have
not yet been verified on hardware.

### Light state refresh

From v0.10.2, individual light entities are actively read every 30 seconds
while their proxy connection is healthy. This also works for imported lamps
without unsolicited status publications and without detected motion/sensor
entities, such as the reported RS PRO 5100 SC. The integration uses the same
bound model Get requests as during setup. On the RS PRO 5100 SC, Peter reported
that the dashboard followed a complete cycle with 30-second polling on v0.11.0.
The separate LC entity stayed stable during his test. [Hardware report](https://github.com/matze19999/steinel-ble/issues/9#issuecomment-7656656419)

Set **Light state polling interval** in *Configure* to change the delay
between cycles; `0` disables background light polling. Slow or unanswered
queries can extend a cycle. Read timeouts preserve the last confirmed state.
Light commands take priority between queries. Background reads use an
existing connection and do not wake a node disconnected by the idle option.

If the Light LC controller repeatedly times out, turn off **Poll Light LC
controller state in the background** for that entry. The main light's other
models still poll. Startup and explicit refreshes can still query Light LC.
The Light LC Light OnOff Get (`0x8299`) uses its own five-second read timeout.

To read a specific light immediately, use *Developer tools → Actions*:

```yaml
action: homeassistant.update_entity
target:
  entity_id: light.your_steinel_lamp
```

Replace the example with the actual light entity. You can also select its
separate light-controller entity. Explicit updates can reconnect when needed;
they do not reload the integration or switch the lamp. Mesh group lights keep
an assumed state and are not actively queried as a group.

Device diagnostics include `runtime.light_state_reads`, keyed by element
address, with the last attempt/success, reason (`startup`, `poll`, `manual`)
and errors per Get opcode. The `completed` flag shows whether the latest set
of reads reached its end, including any timeouts. Debug logs identify
successful reads and missing replies, which helps compare a complete
motion/dimming/off cycle with HA.

### Explicit native automation actions

From v0.12.0, every bound Light LC Server gets two buttons, independently of
whether the integration has discovered a separate motion/presence sensor:

- **Resume automatic lighting** reads the current LC and occupancy modes and
  explicitly enables both, requiring confirmed replies. It does not send a
  main-light brightness/on/off command or change timings, thresholds, scenes
  or publications. It enables the LC flags; it does not restore a saved app
  operating profile or infer why automation stopped.
- **Start native light cycle** enables those modes and sends an LC Light
  OnOff Set with target On to the controller. The lamp's LC state machine
  handles its configured timing and transitions. Real motion can extend a
  cycle; the standby configuration may retain basic light. The command's
  acknowledgement confirms acceptance, not completion of the full cycle.

These are explicit operations. Normal main-light on/off remains manual and
does not automatically enable LC settings. The existing permanent-light
switch still has its own sensor-discovery eligibility. New actions do not
require that switch to exist. Peter reported a successful native full-light,
basic-light and off cycle with unmodified v0.12.0. Recovery of previously
disabled automation is still unconfirmed: both mode flags were already on
in his recovery-button test, and the earlier cause remains open.

Use the device page or the standard `button.press` action in an automation:

```yaml
action: button.press
target:
  entity_id: button.your_lamp_resume_automatic_lighting
```

Select the actual button entity rather than copying the example ID. Each
operation targets its bound controller address, without group broadcasts or
an HA turn-off timer. `runtime.lc_actions` records the action, before/after
modes, current phase, acknowledgement and any error for each controller.

The diagnostic **Read sensor values** button is available when the imported
or configured node has bound SIG Sensor Servers. It sends one unfiltered
Sensor Get per such element. Valid decoded motion, presence and lux can then
create entities through observed-value discovery. The action does not change
model bindings/publications. With default settings it does not start continuous
sensor polling. From v0.13.0 it remembers valid capabilities locally for the
separate opt-in polling option below. A motion
entity created from one read does not prove that future motion events will
be published; firmware support and subsequent reports still need checking.

Compare a read at rest with one during movement, including when daylight
keeps the light off. `runtime.sensor_reads` contains timestamps, property IDs,
raw Sensor Status payloads and errors; `sensor_values`/`sensor_raw_values`
show the existing decoder's results. If the motion properties are absent,
no movement is invented from the lamp's on/off state.

`runtime.sensor_property_reads` reports the latest attempt, reply and error
for each scheduled property read by element. `runtime.sensor_reads` records
unfiltered SIG Sensor Gets such as those from **Read sensor values**. The
polling property list describes the configured plan. A confirmed diagnostic
reply and a decoded value show what the lamp actually returned.

On a locally provisioned Spot DUO SC (product 6994, firmware 9.1.27), v0.13.2
found two SIG Sensor Servers after the model list timed out. A startup read
confirmed Motion Sensed (`0x0042`) at the primary address plus two and Present
Ambient Light Level (`0x004E`) at the primary address plus three. Both entities
appeared in Home Assistant. Later state changes and native motion-triggered
lighting during an active BLE connection still need hardware verification.

### Optional polling of learned SIG sensor values

From v0.13.0, **Poll additionally learned SIG sensor values** in *Configure*
enables repeated reads after a successful sensor observation. It is off by
default, preserving passive-only discovery. To use it:

1. Enable the option and choose a sensor polling interval (minimum 2 seconds;
   the default remains 90 seconds).
2. Press **Read sensor values** once. Valid motion `False` and zero lux are
   accepted. The successful Get remembers supported property names in the
   local HA `sig_sensor_properties` cache, without writing lamp configuration.
3. Keep the proxy connection available. Subsequent cycles use an unfiltered
   SIG Sensor Get for all learned properties of each element, including
   elements that also expose the vendor extension. No repeated button press
   or reload is needed, and the learned plan survives an HA restart.

When enabled, later valid SIG reports can also expand the plan. A waiting
loop with no learned properties sends no extra requests. Declared properties
remain separate; unrelated vendor reads keep their existing route. An
explicit model/sensor rescan clears the learned cache. With the option off,
received data can still create entities without starting active reads.

There is one Get per learned element per cycle, not one per property. Reads
are serialized and background learned reads skip busy light commands and
idle/offline connections. They do not change bindings or publications. The
interval is a delay after a cycle completes; response times and timeouts add
to the actual cadence. Two elements at two seconds can produce roughly one
Get per second before responses, segmentation, retransmissions and relays.
The short interval is available for testing, not a confirmed low-load setting
for permanent use. Polling can miss pulses shorter than its effective cycle.

A confirmed clear report changes motion to off. A timeout does not invent a
clear or reset the last confirmed state; unknown data remains unknown. Review
`runtime.sensor_reads` (`reason: poll`, timestamps/errors) and
`runtime.sensor_polling_properties` to assess actual results.

Peter tested v0.13.0 on an RS PRO 5100 SC (7509, firmware 4.2.29). At a
two-second interval, automatic reads detected motion and cleared it after he
left the corridor. The polling plan survived an HA restart, and polling
resumed without another manual read. Long-term operation at that interval,
motion detection in daylight, and recovery after an automation failure
still need testing. [Hardware report](https://github.com/matze19999/steinel-ble/issues/9#issuecomment-7674170516)

That lamp returned `c409ffffff` for illuminance. The Sensor Status carries
Present Ambient Light Level (`0x004E`) with the value `0xFFFFFF`, which
indicates an unknown reading. [Bluetooth SIG Device Properties](https://btprodspecificationrefs.blob.core.windows.net/device-properties/Device_Properties.pdf#page=38) · [Illuminance encoding](https://btprodspecificationrefs.blob.core.windows.net/gatt-specification-supplement/GATT_Specification_Supplement.pdf#page=124)

### Optional direct status publication for imported lamps

From v0.11.0, *Configure* offers **Send direct light updates to HA only if the
Mesh publication target is empty** for imported entries. It is off by default
and deliberately changes one lamp configuration setting when enabled.

The integration reads the primary element's already-bound Light Lightness
Server (`0x1300`). Only if its publication target is unassigned does it set
the target to this entry's reserved HA sender, using the AppKey index chosen
during import, default TTL, publication period 0 and no retransmissions.
Period 0 disables periodic publications; change-triggered reports can still
arrive while HA's proxy connection is active, as tested by the RS5100
contributor. This does not add model bindings or subscriptions and does not
configure remote nodes or the separate LC controller's publications.

New imports remember their selected AppKey index. For older entries, enter
the index originally selected from the app export in the additional field
(0–4095). It is not necessarily 0, and is distinct from the reserved HA
sender address. No reset or reimport is needed. If the index is known from
the import, a different value is rejected.

Existing nonzero targets are preserved exactly, even if they already point
to HA. An existing manual publication is not adopted as managed by this
option. Before writing an empty target, HA saves the original and expected
configuration. On disabling, it restores the unassigned target at the next
successful connection only if the current full configuration still matches
what this entry set. If another client changed it, that configuration is
preserved. A failed or lost acknowledgement is recorded and checked again
after reconnection. These records contain no Mesh key material.

Check `runtime.model_publications` in diagnostics for the read/confirmation
result and action: `configured_empty`, `already_managed`, `preserved_existing`,
`restored_unassigned` or `preserved_external_change`. Configuration failures
leave light polling available. Peter reported immediate on/off updates after
enabling this option on his RS PRO 5100 SC with v0.11.0. Restoring an empty target
after disabling the option still needs a hardware test. [Hardware report](https://github.com/matze19999/steinel-ble/issues/9#issuecomment-7656656419)

The separate LC entity represents controller state, not measured physical
brightness. In standby/basic-light situations it can differ from the main
light. Its LC OnOff status now has authority over a different Generic OnOff
control-point reply from the same LC-only element. For an LC poll-cycle
comparison, keep light polling enabled and capture the `Light status` debug
lines, including source element, opcode and payload. To isolate the primary
lamp's existing direct publication from background polling, temporarily set
the light polling interval to 0.

### Connection options

Open *Settings → Devices & services → STEINEL Connect Bluetooth Mesh*, select
the device and choose *Configure* to adjust:

- BLE connection and Provisioning Invite attempts;
- the acknowledged Mesh command timeout;
- the sensor polling interval;
- the light state polling interval (30 seconds by default, 0 to disable);
- remembered-brightness restoration and its delay; and
- optional release of an idle BLE connection and the idle delay; and
- the time after which a missing Bluetooth advertisement marks the device as
  unreachable; and
- a one-time rescan of Composition Data and sensor properties.

Changing an option reloads only that device. Persistent BLE connections remain
the default and provide the fastest response. Enabling idle disconnect frees a
proxy connection slot after the configured period, but the next command must
first reconnect and therefore responds more slowly. In testing with a XIAO
ESP32S3 Bluetooth proxy and an L 845 C, a command after an idle disconnect took
approximately 12 seconds. The actual delay depends on signal quality, proxy
load and the STEINEL device. Unexpected connection losses are handled in the
background with exponential backoff.

During HA startup, devices with cached composition load as unavailable and
connect in the background. Once HA is running and a proxy is reachable, the
entry reloads to finish discovery. Pending discovery preserves existing
entity-registry entries; sequence/IV updates do not trigger premature reloads.

The rescan option is a one-time action when saving: it clears the model and
sensor discovery cache and reloads the device, even if no other option changed.
It returns to off afterward. Updating from versions before 0.7.1 automatically
repeats sensor discovery once with the corrected sensor parser; no reset or
reimport is needed.

Home Assistant's device diagnostics download includes model composition,
detected sensor properties, active and passive reachability, last
advertisement, connection state, reconnect count, Bluetooth source and RSSI.
`sensor_raw_values` includes the decoded properties' raw value bytes (without
their packed headers), alongside `sensor_values`.
NetKey, AppKey, Device Key and Static OOB values are always redacted.

A lamp can expose both a physical light element and a separate Light LC
control element. The latter is named **Light control (0x...)**, with its Mesh
element address, rather than appearing as a second identically named light.
These entities control different Mesh models and do not necessarily represent
two separate bulbs.

A missing status reply causes the individual light command to fail; it does
not mark every sensor unavailable while BLE remains connected. Actual
transport errors start background reconnection automatically.

If commands still time out, download device diagnostics before reloading the
entry. `mesh_receive_counts` separates unrelated network traffic
(`network_other_key`), an IVI mismatch (`network_iv_mismatch`), failed network
authentication (`network_invalid`), and authenticated Network/Access messages.
A matching NID or IVI alone does not prove the NetKey or full IV Index is correct.
An `access_other_key` count indicates an application-key identifier mismatch;
`access_invalid` includes failed Access authentication or malformed messages.
These counters reset when the Mesh connection is recreated. Share the
integration's diagnostics and debug log, not the original App JSON export.
`mesh_iv_state` also shows the local and transmit IV Index, IV Update state,
and the most recently authenticated beacon's public IV and flag fields. Beacon
authentication follows the Bluetooth Mesh Protocol specification, including
its Secure Network and Mesh Private beacon test vectors.

## How it works

After provisioning, the integration:

1. reconnects through the best connectable Bluetooth path;
2. configures the Mesh Proxy filter for the node;
3. reads the node's Composition Data;
4. adds the application key;
5. binds supported Generic, Light and known STEINEL vendor models; and
6. creates entities only for applicable elements and model families.

Both outgoing and incoming segmented lower-transport messages are supported.
GATT Proxy fragments belonging to one PDU are sent together, including when
access messages and transport acknowledgements are produced concurrently.
Normal control uses acknowledged access messages so returned device states can
be reflected in Home Assistant.

## Troubleshooting

Enable debug logging when investigating a connection, reset or provisioning
problem:

```yaml
logger:
  logs:
    custom_components.steinel_ble: debug
```

Bluetooth Mesh Provisioning and Proxy advertisements can take time to change
after provisioning or reset. The integration clears a stale GATT service cache
where supported and retries setup automatically.

### Advertisement visible but connection unavailable

A Mesh Proxy advertisement (`0x1828`) and its RSSI only prove that a scanner
received the lamp's advertisement. They do not prove that HA currently has
a resolvable connection path, a free connection slot or a working GATT link.
In particular, `No backend with an available connection slot that can reach
address` is raised during HA backend selection, before a GATT connection to
the lamp can be attempted. It can also mean stale connectable history or a
missing device path; it does not by itself prove that all slots are full.

From v0.10.1, download the STEINEL entry's diagnostics while it is connecting
or after a failed attempt. `runtime.connection` contains the current `phase`,
outer `attempt`/`attempt_limit`, and `last_failure` with its phase, exception
type, message and time. Important phases are:

| Phase | Meaning |
| --- | --- |
| `waiting_proxy_lock` | Waiting for another STEINEL entry's connection attempt |
| `selecting_device` | Looking up the device in HA's connectable history |
| `establishing_connection` | HA backend selection and BLE/GATT establishment |
| `backend_selection` in `last_failure` | HA reported no usable backend/path/slot |
| `checking_proxy_service` | GATT connected; checking the live Mesh Proxy service |
| `subscribing` | Enabling Mesh Proxy Data Out notifications |
| `synchronizing_iv` | Waiting for authenticated Mesh IV state |
| `initializing_proxy_filter` | Sending the Mesh proxy filter configuration |
| `connected` | GATT and Mesh proxy initialization completed |

`bluetooth.connection_reachability` supplies HA's own explanation, including
scanner/path/slot information when available. Compare it with the connectable
advertisement, `passive_advertisement`, and `device_in_connectable_history`.
History presence is not proof of a currently usable path. The advertised
`source` is a scanner's sighting, not confirmation of the chosen GATT backend.

The **Bluetooth advertisement signal** diagnostic sensor is disabled by
default. When enabled on the device page, it reads Home Assistant's cached
connectable advertisement every 30 seconds. It shows the last RSSI in dBm,
the scanner source, and the original measurement time. The `stale` attribute
marks readings at least three minutes old. The last reading remains visible
when no newer advertisement is cached. This sensor reflects advertisements
received by the scanner. Mesh availability and an active GATT link's signal
strength are independent of this value.

The v0.14.0 hardware test on product 7586 confirmed that the sensor reported
the Raspberry Pi 4 as its scanner and that `measured_at` advanced with new
readings. A local entity-registry migration preserved the previous entity
ID and activation. The test used the release's RSSI measurement code. The
two recorded samples were about 16 and 26 seconds old. The transition at
180 seconds is covered by an automated test and still awaits a hardware
observation.
[Hardware report](https://github.com/matze19999/steinel-ble/issues/10#issuecomment-7812949658)

For detailed backend selection, temporarily enable these additional loggers
under `logger.logs` and capture one STEINEL reload:

```yaml
habluetooth: debug
bleak_retry_connector: debug
bleak.backends.bluezdbus: debug
```

Close the STEINEL app and other clients, then compare the attempt with the
lamp nearer the adapter. Include HA/Core/OS and integration versions, the
integration diagnostics and the Bluetooth integration/adapter diagnostics in
the issue. For the reported RS5100 (7509 / firmware 4.2.29), the underlying
connection problem still needs hardware evidence; v0.10.1 improves diagnosis
and retry handling. A reset or reimport is not required for this update.

For a failed automatic reset, first verify that:

- the STEINEL mobile app is fully closed;
- no phone or other Bluetooth client is connected to the lamp;
- the lamp was power-cycled immediately before setup was confirmed;
- the Bluetooth proxy has a free connection slot and a reliable signal; and
- the device is still visible to Home Assistant as connectable.

## Limitations

- Automatic Global Reset depends on a short device-specific startup window and
  may require repeating the power-cycle procedure.
- The L 845 C is the primary hardware used for real-device validation. Other
  devices are detected by their advertised services and model composition, but
  not every STEINEL product and firmware version has been tested.
- Sensor support depends on the device's STEINEL Sensor Extension or standard
  SIG Sensor Server and the properties each exposes.
- Scene management, additional vendor-specific settings, firmware updates and
  Bluetooth Mesh BLOB/DFU are not currently exposed.
- A device without imported credentials is either
  provisioned as new or reset from its previous network during setup.

## Development

GitHub Actions is disabled for this repository. Run the checks locally before
submitting changes:

```bash
python -m pip install -r requirements-test.txt
ruff check custom_components tests
ruff format --check custom_components tests
pytest
```

## Contributing

Issues and pull requests are welcome. Reports from STEINEL Connect products
other than the L 845 C are particularly useful. Please include the model,
firmware version, discovered Composition Data and relevant debug logs where
possible, but never publish mesh keys or other credentials.

## Legal

This is an independent, community-built integration. It is **not** affiliated
with, endorsed by, or sponsored by STEINEL Vertrieb GmbH or any of its
affiliates. "STEINEL" and the STEINEL logo are trademarks of their respective
owner and are used solely to identify the products with which this integration
interoperates.

No STEINEL software, firmware or copyrighted application assets are included
in this repository. The protocol implementation is independent work based on
reverse-engineering for interoperability purposes.

Licensed under the [MIT License](https://github.com/matze19999/steinel-ble/blob/main/LICENSE).
